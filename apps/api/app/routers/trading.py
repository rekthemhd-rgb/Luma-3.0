from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import (
    broker_tools,
    finance_tools,
    governance,
    models,
    research,
    second_brain,
    trading_strategies,
    user_model,
    vault,
)
from libs.core.schemas import (
    BrokerAccountCreate,
    BrokerAccountRead,
    BrokerPositionRead,
    MarketIntelResponse,
    MarketDataResponse,
    StrategyProfileCreate,
    StrategyProfileRead,
    StrategyProfileUpdate,
    TradeApprovalRequest,
    TradeConfigRead,
    TradeConfigUpdate,
    TradeExecutionRead,
    TradeProposalCreate,
    TradeProposalRead,
    BacktestRequest,
    BacktestMetrics,
    TradePostmortemRead,
)

from ..deps import get_current_user, get_db
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/trading", tags=["trading"])




def _resolve_trading_mode(config: models.TradeConfig) -> str:
    if config.trading_mode:
        return config.trading_mode.upper()
    return "PAPER" if config.paper_trading_enabled else "BACKTEST"


def _is_live_enabled(config: models.TradeConfig) -> bool:
    return bool(config.live_toggle and config.live_confirmed_at and _resolve_trading_mode(config) == "LIVE")


def _get_trade_config(session: Session, user: models.User) -> models.TradeConfig:
    config = (
        session.query(models.TradeConfig)
        .filter(models.TradeConfig.user_id == user.id)
        .first()
    )
    if not config:
        config = models.TradeConfig(user_id=user.id)
        session.add(config)
        session.flush()
    return config


def _get_finance_tool() -> finance_tools.FinanceTool:
    return finance_tools.StooqFinanceClient()


def _get_finance_tool_dep() -> finance_tools.FinanceTool:
    return _get_finance_tool()


def _get_broker_tool(
    session: Session,
    user: models.User,
    config: models.TradeConfig,
    broker_account_id: int | None = None,
) -> tuple[broker_tools.BrokerTool, models.BrokerAccount | None]:
    mode = _resolve_trading_mode(config)
    if mode == "BACKTEST":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backtest mode only")
    if mode == "PAPER":
        return broker_tools.IBKRPaperClient(), None
    if mode == "LIVE":
        if not _is_live_enabled(config):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Live trading disabled")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Live broker not configured")
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported trading mode")


def _get_broker_tool_dep(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
) -> tuple[broker_tools.BrokerTool, models.BrokerAccount | None]:
    config = _get_trade_config(session, user)
    return _get_broker_tool(session, user, config)


def _get_latest_price(finance_tool: finance_tools.FinanceTool, ticker: str) -> float | None:
    bars = finance_tool.prices(ticker, "1mo")
    if not bars:
        return None
    return bars[-1].close


def _risk_profile_from_config(config: models.TradeConfig) -> dict[str, float]:
    return {
        "max_position_size": config.max_position_size,
        "max_daily_loss": config.max_daily_loss,
        "max_trades_per_day": float(config.max_trades_per_day),
        "confidence_bias": 0.6,
    }


def _get_research_fetcher() -> research.WebFetcher:
    return research.WebFetcher()


def _get_research_fetcher_dep() -> research.WebFetcher:
    return _get_research_fetcher()


def _today_window() -> tuple[datetime, datetime]:
    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def _daily_loss(session: Session, user: models.User) -> float:
    start, end = _today_window()
    executions = (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user.id,
            models.TradeExecution.filled_at.isnot(None),
            models.TradeExecution.filled_at >= start,
            models.TradeExecution.filled_at <= end,
        )
        .all()
    )
    return sum(exec_item.realized_pnl or 0.0 for exec_item in executions)


def _trades_today(session: Session, user: models.User) -> int:
    start, end = _today_window()
    return (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user.id,
            models.TradeExecution.placed_at.isnot(None),
            models.TradeExecution.placed_at >= start,
            models.TradeExecution.placed_at <= end,
        )
        .count()
    )


def _enforce_risk_limits(
    session: Session,
    user: models.User,
    config: models.TradeConfig,
    instrument: str,
    size: float,
) -> None:
    if config.instrument_whitelist and instrument not in config.instrument_whitelist:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Instrument not whitelisted")
    if size > config.max_position_size:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Position size exceeds limit")
    if _daily_loss(session, user) <= -abs(config.max_daily_loss):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Daily loss limit reached")
    if _trades_today(session, user) >= config.max_trades_per_day:
        user_model.record_signal(
            session,
            user.id,
            "overtrade",
            {"max_trades_per_day": config.max_trades_per_day},
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Trade count limit reached")


def _suggest_size(
    strategy: models.StrategyProfile | None,
    config: models.TradeConfig,
    price: float | None,
) -> tuple[float, str]:
    rules = strategy.rules_json if strategy else {}
    size = rules.get("fixed_size")
    note = ""
    if size is None and price and rules.get("max_notional"):
        size = float(rules["max_notional"]) / price
        note = f"Rule-based sizing using max_notional {rules['max_notional']}."
    if size is None:
        size = config.max_position_size
        note = "Defaulting to max position size limit."
    size = min(float(size), config.max_position_size)
    return float(size), note


@router.get("/market-intel", response_model=MarketIntelResponse)
def market_intel(
    query: str = Query(..., min_length=2),
    fetcher: research.WebFetcher = Depends(_get_research_fetcher_dep),
):
    sources, summary_md = research.run_research(query, fetcher)
    return MarketIntelResponse(
        query=query,
        summary_md=summary_md,
        sources=[source.__dict__ for source in sources],
    )


@router.get("/config", response_model=TradeConfigRead)
def get_trade_config(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    config = _get_trade_config(session, user)
    return TradeConfigRead(**{**config.__dict__, "live_enabled": _is_live_enabled(config), "trading_mode": _resolve_trading_mode(config)})


@router.patch("/config", response_model=TradeConfigRead)
def update_trade_config(
    payload: TradeConfigUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    config = _get_trade_config(session, user)
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        setattr(config, key, value)
    config.updated_at = datetime.utcnow()
    session.add(config)
    return TradeConfigRead(**{**config.__dict__, "live_enabled": _is_live_enabled(config), "trading_mode": _resolve_trading_mode(config)})




@router.post("/live/confirm")
def confirm_live_trading(
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    phrase = (payload.get("phrase") or "").lower().strip()
    if phrase not in {"enable live trading", "live trading best?tigen", "live trading aktivieren"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid confirmation phrase")
    config = _get_trade_config(session, user)
    config.live_confirmed_at = datetime.utcnow()
    if _resolve_trading_mode(config) == "LIVE" and config.live_toggle:
        config.live_enabled = True
    session.add(config)
    return {"live_enabled": _is_live_enabled(config)}

@router.post("/broker-accounts", response_model=BrokerAccountRead)
def create_broker_account(
    payload: BrokerAccountCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    secret = vault.store_secret(payload.token)
    account = models.BrokerAccount(
        user_id=user.id,
        provider=payload.provider,
        token_enc=secret.ciphertext,
        capabilities=payload.capabilities,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(account)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"broker_account_created:{payload.provider}",
            path="/trading/broker-accounts",
            method="POST",
        )
    )
    return BrokerAccountRead.model_validate(account)


@router.get("/broker-accounts", response_model=list[BrokerAccountRead])
def list_broker_accounts(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    accounts = (
        session.query(models.BrokerAccount)
        .filter(models.BrokerAccount.user_id == user.id)
        .order_by(models.BrokerAccount.created_at.desc())
        .all()
    )
    return [BrokerAccountRead.model_validate(item) for item in accounts]


@router.post("/strategies", response_model=StrategyProfileRead)
def create_strategy(
    payload: StrategyProfileCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    strategy = models.StrategyProfile(
        user_id=user.id,
        name=payload.name,
        rules_json=payload.rules_json,
        watchlist=payload.watchlist,
        time_horizon=payload.time_horizon,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(strategy)
    session.flush()
    return StrategyProfileRead.model_validate(strategy)


@router.get("/strategies", response_model=list[StrategyProfileRead])
def list_strategies(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    strategies = (
        session.query(models.StrategyProfile)
        .filter(models.StrategyProfile.user_id == user.id)
        .order_by(models.StrategyProfile.created_at.desc())
        .all()
    )
    return [StrategyProfileRead.model_validate(item) for item in strategies]


@router.patch("/strategies/{strategy_id}", response_model=StrategyProfileRead)
def update_strategy(
    strategy_id: int,
    payload: StrategyProfileUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    strategy = session.get(models.StrategyProfile, strategy_id)
    if not strategy or strategy.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found")
    updates = payload.model_dump(exclude_unset=True)
    for key, value in updates.items():
        if not hasattr(models.StrategyProfile, key):
            continue
        setattr(strategy, key, value)
    strategy.updated_at = datetime.utcnow()
    session.add(strategy)
    return StrategyProfileRead.model_validate(strategy)


@router.get("/watchlist")
def list_watchlist(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    strategies = (
        session.query(models.StrategyProfile)
        .filter(models.StrategyProfile.user_id == user.id)
        .all()
    )
    watchlist: list[str] = []
    for strategy in strategies:
        watchlist.extend(strategy.watchlist or [])
    return {"watchlist": sorted(set(watchlist))}


@router.post("/proposals", response_model=TradeProposalRead)
def create_proposal(
    payload: TradeProposalCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    finance_tool: finance_tools.FinanceTool = Depends(_get_finance_tool_dep),
    fetcher: research.WebFetcher = Depends(_get_research_fetcher_dep),
):
    for field_name in ("thesis", "entry", "exit", "risk_limits", "uncertainty"):
        value = getattr(payload, field_name, "")
        if not str(value).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Missing {field_name}",
            )
    for field_name in ("stop", "target", "invalidation"):
        value = getattr(payload, field_name, None)
        if value is not None and not str(value).strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Empty {field_name}",
            )
    if not 0 <= payload.confidence <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confidence must be between 0 and 1",
        )
    config = _get_trade_config(session, user)
    strategy = None
    if payload.strategy_id is not None:
        strategy = session.get(models.StrategyProfile, payload.strategy_id)
        if not strategy or strategy.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found")
    bars = finance_tool.prices(payload.instrument, "1mo")
    last_price = bars[-1].close if bars else None

    size = payload.size
    sizing_note = payload.position_sizing or ""
    if size is None:
        size, note = _suggest_size(strategy, config, last_price)
        sizing_note = sizing_note or note
    if not sizing_note:
        sizing_note = "Position size validated against configured risk limits."

    _enforce_risk_limits(session, user, config, payload.instrument, size)

    sources = None
    summary_md = None
    if payload.research_query:
        sources, summary_md = research.run_research(payload.research_query, fetcher)

    strategy_signal = None
    if strategy and (strategy.rules_json or {}).get("strategy_type"):
        strategy_type = str(strategy.rules_json.get("strategy_type"))
        if bars:
            try:
                strategy_signal = trading_strategies.generate_signal(
                    strategy_type,
                    bars,
                    _risk_profile_from_config(config),
                )
            except ValueError:
                strategy_signal = None

    thesis = strategy_signal.thesis if strategy_signal else payload.thesis
    entry = strategy_signal.entry if strategy_signal else payload.entry
    stop = strategy_signal.stop if strategy_signal else (payload.stop or "Not specified.")
    target = strategy_signal.target if strategy_signal else (payload.target or "Not specified.")
    invalidation = (
        strategy_signal.invalidation if strategy_signal else (payload.invalidation or "Not specified.")
    )

    rationale_md = "\n\n".join(
        [
            "# Thesis",
            thesis,
            "",
            "# Entry",
            entry,
            "",
            "# Exit",
            payload.exit,
            "",
            "# Stop",
            stop,
            "",
            "# Target",
            target,
            "",
            "# Position Sizing",
            sizing_note or "Rule-based sizing applied.",
            "",
            "# Confidence",
            str(strategy_signal.confidence if strategy_signal else payload.confidence),
            "",
            "# Uncertainty",
            payload.uncertainty,
            "",
            "# Invalidation",
            invalidation,
        ]
    )
    risk_md = "\n\n".join(
        [
            "# Risk Limits",
            payload.risk_limits,
            "",
            f"- Max position size: {config.max_position_size}",
            f"- Max daily loss: {config.max_daily_loss}",
            f"- Max trades per day: {config.max_trades_per_day}",
        ]
    )
    if summary_md:
        rationale_md = f"{rationale_md}\n\n# Market Intel\n{summary_md}"
    if payload.memory_query:
        _, _, memory_context = second_brain.retrieve_context(
            session,
            user.id,
            payload.memory_query,
            limit=3,
        )
        if memory_context:
            rationale_md = f"{rationale_md}\n\n# Second Brain Context\n{memory_context}"

    proposal = models.TradeProposal(
        user_id=user.id,
        strategy_id=payload.strategy_id,
        instrument=payload.instrument,
        side=payload.side,
        size=size,
        order_type=payload.order_type,
        limit_price=payload.limit_price,
        rationale_md=rationale_md,
        sources_json=[source.__dict__ for source in sources] if sources else None,
        risk_md=risk_md,
        confidence=payload.confidence,
        uncertainty=payload.uncertainty,
        status="proposed",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(proposal)
    session.flush()
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"trade_proposal_created:{proposal.instrument}:{proposal.side}",
            path="/trading/proposals",
            method="POST",
        )
    )
    create_hud_card(
        session,
        user.id,
        "trade_proposal",
        {"proposal_id": proposal.id, "instrument": proposal.instrument, "status": proposal.status},
        priority=70,
    )
    event_bus.publish("trade_update", {"proposal_id": proposal.id, "status": proposal.status})
    return TradeProposalRead.model_validate(proposal)




@router.post("/backtest", response_model=BacktestMetrics)
def run_backtest(
    payload: BacktestRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    finance_tool: finance_tools.FinanceTool = Depends(_get_finance_tool_dep),
):
    instrument = payload.instrument
    bars = finance_tool.prices(instrument, "1y")
    if payload.lookback_days:
        bars = bars[-payload.lookback_days :]
    if len(bars) < 10:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Not enough data for backtest")
    strategy = None
    strategy_type = payload.strategy_type
    if payload.strategy_id is not None:
        strategy = session.get(models.StrategyProfile, payload.strategy_id)
        if not strategy or strategy.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Strategy not found")
        strategy_type = (strategy.rules_json or {}).get("strategy_type")
    if not strategy_type:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing strategy_type")

    equity = 1.0
    peak = 1.0
    returns = []
    trades = 0
    for idx in range(5, len(bars) - 1):
        window = bars[: idx + 1]
        try:
            signal = trading_strategies.generate_signal(
                strategy_type,
                window,
                _risk_profile_from_config(_get_trade_config(session, user)),
            )
        except ValueError:
            continue
        entry = window[-1].close
        exit_price = bars[idx + 1].close
        if entry == 0:
            continue
        pnl = (exit_price - entry) / entry if signal.side == "buy" else (entry - exit_price) / entry
        equity *= (1 + pnl)
        returns.append(pnl)
        trades += 1
        if equity > peak:
            peak = equity
    if not trades:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No trades generated")
    total_return = equity - 1.0
    avg_return = sum(returns) / len(returns)
    win_rate = len([r for r in returns if r > 0]) / len(returns)
    max_drawdown = 0.0
    equity = 1.0
    peak = 1.0
    for pnl in returns:
        equity *= (1 + pnl)
        peak = max(peak, equity)
        drawdown = (peak - equity) / peak
        max_drawdown = max(max_drawdown, drawdown)

    return BacktestMetrics(
        instrument=instrument,
        strategy=strategy_type,
        trades=trades,
        win_rate=win_rate,
        total_return=total_return,
        average_return=avg_return,
        max_drawdown=max_drawdown,
    )

@router.get("/market-data", response_model=MarketDataResponse)
def market_data(
    ticker: str = Query(..., min_length=1),
    finance_tool: finance_tools.FinanceTool = Depends(_get_finance_tool_dep),
):
    price = _get_latest_price(finance_tool, ticker)
    broker = broker_tools.IBKRPaperClient(market_data_provider=lambda symbol: price)
    quote = broker.get_market_data(ticker)
    return MarketDataResponse(ticker=quote.ticker, price=quote.price, source=quote.source)


@router.get("/proposals", response_model=list[TradeProposalRead])
def list_proposals(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    proposals = (
        session.query(models.TradeProposal)
        .filter(models.TradeProposal.user_id == user.id)
        .order_by(models.TradeProposal.created_at.desc())
        .all()
    )
    return [TradeProposalRead.model_validate(item) for item in proposals]


@router.post("/proposals/{proposal_id}/prepare", response_model=TradeExecutionRead)
def prepare_trade(
    proposal_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    broker_bundle: tuple[broker_tools.BrokerTool, models.BrokerAccount | None] = Depends(_get_broker_tool_dep),
):
    proposal = session.get(models.TradeProposal, proposal_id)
    if not proposal or proposal.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    config = _get_trade_config(session, user)
    _enforce_risk_limits(session, user, config, proposal.instrument, proposal.size)
    broker, account = broker_bundle
    mode = _resolve_trading_mode(config)
    if mode == "BACKTEST":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backtest mode only")
    if mode == "LIVE" and not _is_live_enabled(config):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Live trading disabled")
    order_payload = {
        "instrument": proposal.instrument,
        "side": proposal.side,
        "size": proposal.size,
        "order_type": proposal.order_type,
        "limit_price": proposal.limit_price,
        "paper": mode == "PAPER",
        "live_enabled": mode == "LIVE",
        "mode": mode,
    }
    order = broker.prepare_order(order_payload)
    execution = models.TradeExecution(
        proposal_id=proposal.id,
        broker_account_id=account.id if account else None,
        status=order.status,
        order_payload_json=order.payload,
        execution_payload_json=None,
        paper=config.paper_trading_enabled,
        created_at=datetime.utcnow(),
    )
    proposal.status = "prepared"
    proposal.updated_at = datetime.utcnow()
    session.add(execution)
    session.add(proposal)
    return TradeExecutionRead.model_validate(execution)


@router.post("/proposals/{proposal_id}/request-approval")
def request_trade_approval(
    proposal_id: int,
    payload: TradeApprovalRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    proposal = session.get(models.TradeProposal, proposal_id)
    if not proposal or proposal.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    if not payload.explicit_command:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Explicit command required for trade execution",
        )
    config = _get_trade_config(session, user)
    _enforce_risk_limits(session, user, config, proposal.instrument, proposal.size)
    order_payload = {
        "instrument": proposal.instrument,
        "side": proposal.side,
        "size": proposal.size,
        "order_type": proposal.order_type,
        "limit_price": proposal.limit_price,
    }
    mode = _resolve_trading_mode(config)
    if mode == "BACKTEST":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backtest mode only")
    if mode == "LIVE" and not _is_live_enabled(config):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Live trading disabled")
    approval = governance.request_action_intent(
        session,
        user.id,
        "execute_trade",
        {
            "proposal_id": proposal.id,
            "order_payload": order_payload,
            "paper": mode == "PAPER",
            "live_enabled": mode == "LIVE",
            "mode": mode,
            "explicit_command": payload.explicit_command,
        },
        summary_md=f"Execute trade {proposal.instrument} {proposal.side} size {proposal.size}",
        expires_at=datetime.utcnow() + timedelta(hours=2),
    )
    proposal.status = "awaiting_approval"
    proposal.updated_at = datetime.utcnow()
    session.add(proposal)
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": approval.id, "summary": approval.summary_md},
        priority=90,
    )
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "execute_trade"})
    return {"approval_id": approval.id, "status": "pending"}




@router.get("/postmortems", response_model=list[TradePostmortemRead])
def list_postmortems(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    items = (
        session.query(models.TradePostmortem)
        .join(models.TradeExecution, models.TradePostmortem.execution_id == models.TradeExecution.id)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(models.TradeProposal.user_id == user.id)
        .order_by(models.TradePostmortem.created_at.desc())
        .all()
    )
    return [TradePostmortemRead.model_validate(item) for item in items]

@router.get("/executions", response_model=list[TradeExecutionRead])
def list_executions(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    executions = (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(models.TradeProposal.user_id == user.id)
        .order_by(models.TradeExecution.created_at.desc())
        .all()
    )
    return [TradeExecutionRead.model_validate(item) for item in executions]


@router.get("/positions", response_model=list[BrokerPositionRead])
def list_positions(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    executions = (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(models.TradeProposal.user_id == user.id)
        .order_by(models.TradeExecution.created_at.desc())
        .all()
    )
    execution_payloads = []
    for execution in executions:
        payload = dict(execution.order_payload_json or {})
        payload["realized_pnl"] = execution.realized_pnl
        execution_payloads.append(payload)
    broker = broker_tools.IBKRPaperClient(executions=execution_payloads)
    return [
        BrokerPositionRead(
            instrument=item.instrument,
            quantity=item.quantity,
            realized_pnl=item.realized_pnl,
            average_price=item.average_price,
        )
        for item in broker.get_positions()
    ]
