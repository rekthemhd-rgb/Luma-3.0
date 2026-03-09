from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import (
    autonomy,
    approvals,
    backup_orchestrator,
    broker_tools,
    capture,
    data_access,
    dev_copilot,
    governance,
    google_oauth,
    home_assistant,
    knowledge_vault,
    models,
    reliability,
    self_update,
    user_model,
    vault,
)
from libs.core.gmail_client import GmailClient
from libs.core import learning, style
from libs.core.schemas import (
    ApprovalDecision,
    ApprovalRequestCreate,
    ApprovalRequestRead,
    FireTvCommandRequest,
    SafeApplyRequest,
)

from ..calendar_actions import apply_calendar_action
from ..contact_intelligence import upsert_contact_from_name
from ..firetv_control import execute_firetv_command
from ..followup_intelligence import create_follow_up
from ..pc_control import execute_pc_control_action, execute_pc_control_plan
from ..pc_control_fallback import is_pc_control_fallback_active, record_pc_control_execution_result
from libs.core.workstyle import apply_updates, get_or_create_work_style
from ..deps import (
    ensure_device_scopes,
    get_current_user,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
    require_roles,
)
from ..event_bus import event_bus
from .hud import create_hud_card
from . import devops

router = APIRouter(prefix="/approvals", tags=["approvals"])
APPROVAL_TIER_AUTO = "auto"
APPROVAL_TIER_CONFIRM = "confirm"
APPROVAL_TIER_2FA = "2fa"
TWO_FA_ACTION_TYPES = {
    "execute_trade",
    "delete_data",
    "deploy",
    "rollback",
    "self_update_deploy",
    "self_update_rollback",
    "devmode_apply_patch",
    "devops_apply_patch_safe",
}


def _approval_tier(request: models.ApprovalRequest) -> str:
    action_type = str(request.action_type or "").strip().lower()
    if action_type in TWO_FA_ACTION_TYPES:
        return APPROVAL_TIER_2FA
    contract = autonomy.get_action_contract(action_type)
    risk = autonomy.classify_risk(contract, requires_confirmation=True)
    if risk == autonomy.RiskLevel.LOW:
        return APPROVAL_TIER_AUTO
    return APPROVAL_TIER_CONFIRM


def _approval_metadata(request: models.ApprovalRequest) -> dict:
    contract = autonomy.get_action_contract(request.action_type)
    risk = autonomy.classify_risk(contract, requires_confirmation=True)
    if risk == autonomy.RiskLevel.HIGH:
        risk_label = "high"
    elif risk == autonomy.RiskLevel.MEDIUM:
        risk_label = "medium"
    else:
        risk_label = "low"
    rollback_hint = None
    if contract.undo_strategy and contract.undo_strategy not in {"none", "noop"}:
        rollback_hint = f"undo_strategy:{contract.undo_strategy}"
    return {"risk_label": risk_label, "rollback_hint": rollback_hint, "approval_tier": _approval_tier(request)}


def _approval_response(request: models.ApprovalRequest, *, execution_feedback: dict | None = None) -> dict:
    base = ApprovalRequestRead.model_validate(request).model_dump()
    base.update(_approval_metadata(request))
    if execution_feedback is not None:
        base["execution_feedback"] = execution_feedback
    return base


def _today_window() -> tuple[datetime, datetime]:
    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
    return start, end


def _trade_daily_loss(session: Session, user_id: int) -> float:
    start, end = _today_window()
    executions = (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user_id,
            models.TradeExecution.filled_at.isnot(None),
            models.TradeExecution.filled_at >= start,
            models.TradeExecution.filled_at <= end,
        )
        .all()
    )
    return sum(item.realized_pnl or 0.0 for item in executions)


def _trade_count_today(session: Session, user_id: int) -> int:
    start, end = _today_window()
    return (
        session.query(models.TradeExecution)
        .join(models.TradeProposal, models.TradeExecution.proposal_id == models.TradeProposal.id)
        .filter(
            models.TradeProposal.user_id == user_id,
            models.TradeExecution.placed_at.isnot(None),
            models.TradeExecution.placed_at >= start,
            models.TradeExecution.placed_at <= end,
        )
        .count()
    )


def _log_audit(
    session: Session,
    user_id: int,
    action: str,
    payload: dict,
    path: str,
    method: str,
    correlation_id: str | None = None,
) -> None:
    redacted = approvals.redact_payload(payload)
    serialized = json.dumps(redacted, sort_keys=True, separators=(",", ":"))
    action_value = f"{action}:{serialized}"
    if len(action_value) > 255:
        digest = hashlib.sha256(action_value.encode("utf-8")).hexdigest()[:12]
        suffix = f"...#{digest}"
        prefix = f"{action}:"
        budget = 255 - len(prefix) - len(suffix)
        if budget < 0:
            budget = 0
        action_value = f"{prefix}{serialized[:budget]}{suffix}"
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=action_value,
            path=path,
            method=method,
            correlation_id=correlation_id,
        )
    )


def _approval_correlation(request: models.ApprovalRequest) -> str:
    return f"approval:{request.id}"


def _approval_compliance_payload(
    request: models.ApprovalRequest,
    *,
    extra: dict | None = None,
) -> dict:
    meta = _approval_metadata(request)
    payload = {
        "approval_id": request.id,
        "action_type": request.action_type,
        "action_intent_id": request.action_intent_id,
        "status": request.status.value if hasattr(request.status, "value") else str(request.status),
        "task_id": request.task_id,
        "step_index": request.step_index,
        "approval_tier": meta.get("approval_tier"),
        "risk_label": meta.get("risk_label"),
    }
    if extra:
        payload.update(extra)
    return payload


def _log_approval_compliance(
    session: Session,
    user_id: int,
    event: str,
    request: models.ApprovalRequest,
    *,
    path: str,
    method: str,
    extra: dict | None = None,
) -> None:
    _log_audit(
        session,
        user_id,
        event,
        _approval_compliance_payload(request, extra=extra),
        path,
        method,
        correlation_id=_approval_correlation(request),
    )


@router.post("/request", response_model=ApprovalRequestRead)
def create_request(
    payload: ApprovalRequestCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    expires_at = payload.expires_at or (datetime.utcnow() + timedelta(hours=2))
    request = governance.request_action_intent(
        session,
        user.id,
        payload.action_type,
        payload.action_payload_json,
        payload.summary_md,
        task_id=payload.task_id,
        step_index=payload.step_index,
        expires_at=expires_at,
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": request.id, "summary": payload.summary_md},
        priority=90,
    )
    event_bus.publish("new_approval", {"approval_id": request.id, "action_type": payload.action_type})
    _log_approval_compliance(
        session,
        user.id,
        "approval_request_created",
        request,
        path="/approvals/request",
        method="POST",
    )
    return _approval_response(request)


@router.get("/pending", response_model=list[ApprovalRequestRead])
def list_pending(
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if not user:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "approvals:read")
        user = _resolve_device_user(session, device_token)
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    now = datetime.utcnow()
    pending = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .order_by(models.ApprovalRequest.created_at.asc())
        .all()
    )
    for request in pending:
        if request.expires_at and request.expires_at <= now:
            request.status = models.ApprovalStatus.EXPIRED
            session.add(request)
    pending = [item for item in pending if item.status == models.ApprovalStatus.PENDING]
    return [_approval_response(item) for item in pending]


@router.post("/{approval_id}/approve", response_model=ApprovalRequestRead)
def approve_request(
    approval_id: int,
    payload: ApprovalDecision | None = None,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    execution_feedback: dict | None = None
    if not user:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "approvals:write")
        user = _resolve_device_user(session, device_token)
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    request = session.get(models.ApprovalRequest, approval_id)
    if not request or request.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if request.status != models.ApprovalStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval is not pending")
    payload = payload or ApprovalDecision()
    if _approval_tier(request) == APPROVAL_TIER_2FA:
        provided = str(payload.approval_code or "").strip()
        expected = str(os.getenv("JARVIS_APPROVAL_2FA_CODE", "654321")).strip()
        if not provided or provided != expected:
            _log_approval_compliance(
                session,
                user.id,
                "approval_2fa_failed",
                request,
                path=f"/approvals/{approval_id}/approve",
                method="POST",
            )
            # Persist failed 2FA audit even though request returns HTTP 403.
            session.commit()
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="2FA code required for this approval tier")

    if request.action_type in {
        "send_email",
        "schedule_event",
        "update_event",
        "smarthome_action",
        "execute_trade",
        "write_memory",
        "forget_memory",
        "create_followup",
        "update_work_style",
        "update_contact_profile",
        "update_strategy",
        "firetv_command",
        "delete_data",
        "pc_control_action",
        "pc_control_plan",
    }:
        _ensure_action_intent_linked(session, request)

    request.status = models.ApprovalStatus.APPROVED
    request.approved_at = datetime.utcnow()
    session.add(request)
    if request.action_intent_id:
        governance.update_action_intent_status(session, request.action_intent_id, models.ActionIntentStatus.APPROVED)
    _log_approval_compliance(
        session,
        user.id,
        "approval_approved",
        request,
        path=f"/approvals/{approval_id}/approve",
        method="POST",
    )

    if request.action_type == "send_email":
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        draft_id = request.action_payload_json.get("draft_id")
        draft = None
        if draft_id:
            draft = session.query(models.EmailDraft).filter(models.EmailDraft.external_id == draft_id).first()
            account = (
                session.query(models.OAuthAccount)
                .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
                .first()
            )
            if account:
                client_id = os.getenv("GOOGLE_CLIENT_ID", "")
                client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
                access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
                client = GmailClient(access_token)
                try:
                    reliability.run_with_retry(lambda: client.send_draft(draft_id))
                except Exception as exc:  # noqa: BLE001
                    reliability.record_dead_letter(
                        user_id=user.id,
                        action_type="send_email",
                        payload={"draft_id": draft_id, "approval_id": request.id},
                        error=exc,
                        path=f"/approvals/{approval_id}/approve",
                    )
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail="Email provider failed after retries; moved to dead-letter",
                    ) from exc
        user_model.record_signal(
            session,
            user.id,
            "approved_draft",
            {"draft_id": draft_id},
        )
        learning.record_preference_adjustment(
            session,
            user.id,
            what_changed="email_draft",
            before="draft",
            after="approved",
        )
        learning.record_approval_feedback(session, user.id, "send_email", "approved")

    if request.action_type in {"schedule_event", "update_event"}:
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        apply_calendar_action(session, user, request)
        _record_meeting_preference(session, user, request)
        learning.record_approval_feedback(session, user.id, request.action_type, "approved")

    if request.action_type == "update_tone_profile":
        tone_profile = style.ensure_default_tone_profile(session, user.id)
        payload = request.action_payload_json or {}
        rules = tone_profile.rules_json or {}
        if "brevity_delta" in payload:
            rules["brevity"] = max(0, min(100, int(rules.get("brevity", 50)) + int(payload["brevity_delta"])) )
        if "formality_delta" in payload:
            rules["formality"] = max(0, min(100, int(rules.get("formality", 50)) + int(payload["formality_delta"])) )
        tone_profile.rules_json = rules
        tone_profile.updated_at = datetime.utcnow()
        session.add(tone_profile)

    if request.action_type == "apply_user_model":
        payload = request.action_payload_json or {}
        proposal_id = payload.get("proposal_id")
        proposal = session.get(models.UserModelProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            user_model.apply_proposal(session, proposal)

    if request.action_type == "persist_person_label":
        payload = request.action_payload_json or {}
        label_id = payload.get("person_label_id")
        label = session.get(models.PersonLabel, label_id) if label_id else None
        if label and label.user_id == user.id:
            track = (
                session.query(models.FaceTrack)
                .filter(
                    models.FaceTrack.person_label_id == label.id,
                    models.FaceTrack.embedding_vector.isnot(None),
                )
                .order_by(models.FaceTrack.last_seen_ts.desc())
                .first()
            )
            if track:
                session.add(
                    models.FaceEmbedding(
                        person_label_id=label.id,
                        embedding_vector=track.embedding_vector,
                        created_at=datetime.utcnow(),
                    )
                )

    if request.action_type == "write_memory":
        payload = governance.read_action_intent_payload(session, request)
        content = payload.get("content") or ""
        memory = models.MemoryItem(
            user_id=user.id,
            type=models.MemoryType.SEMANTIC,
            content=content,
            source="approval",
            tags=["approval"],
        )
        session.add(memory)
        session.flush()
        autonomy.record_low_risk_action(
            session,
            user.id,
            "write_memory",
            {"memory_id": memory.id, "source": "approval"},
            "delete_memory_item",
            undo_payload={"memory_id": memory.id},
            source=f"/approvals/{approval_id}/approve",
        )

    if request.action_type == "forget_memory":
        payload = governance.read_action_intent_payload(session, request)
        query_text = payload.get("query") or ""
        if query_text:
            session.query(models.MemoryItem).filter(models.MemoryItem.user_id == user.id).filter(
                models.MemoryItem.content.ilike(f"%{query_text}%")
            ).delete(synchronize_session=False)

    if request.action_type == "create_followup":
        payload = governance.read_action_intent_payload(session, request)
        due_at = payload.get("due_at")
        name = payload.get("name") or "Kontakt"
        suggested_action = payload.get("suggested_action") or f"Erinnere mich an {name}."
        if due_at:
            follow_up = create_follow_up(
                session,
                user,
                source="approval",
                due_at=datetime.fromisoformat(due_at),
                suggested_action=suggested_action,
                contact=None,
            )
            autonomy.record_low_risk_action(
                session,
                user.id,
                "create_followup",
                {"follow_up_id": follow_up.id, "source": "approval"},
                "delete_followup",
                undo_payload={"follow_up_id": follow_up.id},
                source=f"/approvals/{approval_id}/approve",
            )

    if request.action_type == "update_work_style":
        payload = governance.read_action_intent_payload(session, request)
        profile = get_or_create_work_style(session, user.id)
        before = {
            "preferred_response_speed": profile.preferred_response_speed,
            "meeting_density_preference": profile.meeting_density_preference,
            "deep_work_blocks": profile.deep_work_blocks,
            "deep_work_block_length": profile.deep_work_block_length,
            "decision_style": profile.decision_style,
            "language_preference_json": profile.language_preference_json,
            "interruption_tolerance": profile.interruption_tolerance,
        }
        apply_updates(profile, payload.get("updates", {}))
        session.add(profile)
        autonomy.record_low_risk_action(
            session,
            user.id,
            "update_work_style",
            {"profile_id": profile.id, "source": "approval"},
            "restore_work_style",
            undo_payload={"profile_id": profile.id, "created": False, "before": before},
            source=f"/approvals/{approval_id}/approve",
        )

    if request.action_type == "update_contact_profile":
        payload = governance.read_action_intent_payload(session, request)
        name = payload.get("name", "Kontakt")
        tone_profile_id = payload.get("tone_profile_id")
        relationship_type = payload.get("relationship_type")
        communication_style = payload.get("communication_style")
        existing = (
            session.query(models.Contact)
            .filter(models.Contact.user_id == user.id, models.Contact.name.ilike(name))
            .first()
        )
        before = None
        if existing:
            relationship = (
                session.query(models.Relationship)
                .filter(
                    models.Relationship.user_id == user.id,
                    models.Relationship.contact_id == existing.id,
                    models.Relationship.context == "general",
                )
                .first()
            )
            before = {
                "relationship_type": existing.relationship_type,
                "tone_profile_id": existing.tone_profile_id,
                "relationship_id": relationship.id if relationship else None,
                "communication_style": relationship.communication_style.value if relationship else None,
            }
        upsert_contact_from_name(
            session,
            user,
            name=name,
            relationship_type=relationship_type,
            tone_profile_id=tone_profile_id,
            communication_style=communication_style,
        )
        updated = (
            session.query(models.Contact)
            .filter(models.Contact.user_id == user.id, models.Contact.name.ilike(name))
            .first()
        )
        if updated:
            autonomy.record_low_risk_action(
                session,
                user.id,
                "update_contact_profile",
                {"contact_id": updated.id, "source": "approval"},
                "restore_contact_profile",
                undo_payload={
                    "contact_id": updated.id,
                    "created": existing is None,
                    "before": before or {},
                },
                source=f"/approvals/{approval_id}/approve",
            )

    if request.action_type == "update_strategy":
        payload = governance.read_action_intent_payload(session, request)
        strategy_id = payload.get("strategy_id")
        updates = payload.get("updates") or {}
        strategy = session.get(models.StrategyProfile, strategy_id) if strategy_id else None
        if strategy and strategy.user_id == user.id:
            if "notes" in updates:
                strategy.notes = updates.get("notes")
            if "rules_json" in updates:
                strategy.rules_json = updates.get("rules_json")
            if "watchlist" in updates:
                strategy.watchlist = updates.get("watchlist")
            if "time_horizon" in updates:
                strategy.time_horizon = updates.get("time_horizon")
            strategy.updated_at = datetime.utcnow()
            session.add(strategy)
        learning.record_approval_feedback(session, user.id, "update_strategy", "approved")

    if request.action_type == "firetv_command":
        payload = governance.read_action_intent_payload(session, request)
        command_request = FireTvCommandRequest(**payload)
        execute_firetv_command(session, user, command_request, source="approval")

    if request.action_type == "delete_data":
        payload = governance.read_action_intent_payload(session, request)
        kind = payload.get("kind")
        if kind == "memory_item":
            memory_id = payload.get("memory_id")
            if memory_id:
                session.query(models.MemoryItem).filter(models.MemoryItem.id == memory_id).delete()
        elif kind == "memory_forget":
            filters = payload.get("filter") or {}
            query = session.query(models.MemoryItem)
            if filters.get("type"):
                query = query.filter(models.MemoryItem.type == filters.get("type"))
            if filters.get("source"):
                query = query.filter(models.MemoryItem.source == filters.get("source"))
            if filters.get("tag"):
                query = query.filter(models.MemoryItem.tags.contains([filters.get("tag")]))
            query.delete(synchronize_session=False)
        elif kind == "task":
            task_id = payload.get("task_id")
            if task_id:
                session.query(models.Task).filter(models.Task.id == task_id).delete()

    if request.action_type == "execute_trade":
        _require_action_intent(session, request, models.ActionIntentStatus.APPROVED)
        payload = request.action_payload_json or {}
        if not payload.get("explicit_command"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit command required for trade execution",
            )
        proposal_id = payload.get("proposal_id")
        order_payload = payload.get("order_payload") or {}
        mode = payload.get("mode") or ("PAPER" if payload.get("paper", True) else "LIVE")
        if mode == "BACKTEST":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Backtest mode only")
        if mode == "LIVE" and not payload.get("live_enabled"):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Live trading disabled")
        if mode == "LIVE":
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Live broker not configured")
        proposal = session.get(models.TradeProposal, proposal_id) if proposal_id else None
        if not proposal or proposal.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Trade proposal not found")
        config = (
            session.query(models.TradeConfig)
            .filter(models.TradeConfig.user_id == user.id)
            .first()
        )
        if config:
            if config.instrument_whitelist and proposal.instrument not in config.instrument_whitelist:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Instrument not whitelisted")
            if proposal.size > config.max_position_size:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Position size exceeds limit")
            if _trade_daily_loss(session, user.id) <= -abs(config.max_daily_loss):
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Daily loss limit reached")
            if _trade_count_today(session, user.id) >= config.max_trades_per_day:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Trade count limit reached")
        broker = broker_tools.IBKRPaperClient()
        request_payload = {
            **order_payload,
            "paper": payload.get("paper", True),
            "live_enabled": payload.get("live_enabled", False),
        }
        try:
            execution_result = reliability.run_with_retry(lambda: broker.place_order(request_payload))
        except Exception as exc:  # noqa: BLE001
            reliability.record_dead_letter(
                user_id=user.id,
                action_type="execute_trade",
                payload={"proposal_id": proposal_id, "approval_id": request.id, "order": request_payload},
                error=exc,
                path=f"/approvals/{approval_id}/approve",
            )
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Broker execution failed after retries; moved to dead-letter",
            ) from exc
        now = datetime.utcnow()
        execution = models.TradeExecution(
            proposal_id=proposal.id,
            broker_account_id=None,
            status=execution_result.status,
            order_payload_json=order_payload,
            execution_payload_json=execution_result.payload,
            paper=payload.get("paper", True),
            placed_at=now,
            filled_at=now if execution_result.status == "filled" else None,
            realized_pnl=payload.get("realized_pnl"),
            created_at=now,
        )
        proposal.status = "executed"
        proposal.updated_at = now
        session.add(execution)
        session.add(proposal)
        create_hud_card(
            session,
            user.id,
            "trade_execution",
            {"proposal_id": proposal.id, "status": execution.status},
            priority=80,
        )
        event_bus.publish(
            "trade_update",
            {"proposal_id": proposal.id, "status": proposal.status},
        )
        reason = proposal.rationale_md or "trade_execution"
        outcome = "win" if (execution.realized_pnl or 0) > 0 else ("loss" if (execution.realized_pnl or 0) < 0 else "flat")
        suggested = None
        if (execution.realized_pnl or 0) < 0:
            suggested = "Reduce size or tighten stops for this strategy."
        postmortem = models.TradePostmortem(
            execution_id=execution.id,
            reason=reason,
            outcome=outcome,
            error_type=None if execution.status == "filled" else execution.status,
            suggested_adjustment=suggested,
            created_at=datetime.utcnow(),
        )
        session.add(postmortem)
        if suggested and proposal.strategy_id:
            approval = governance.request_action_intent(
                session,
                user.id,
                "update_strategy",
                {"strategy_id": proposal.strategy_id, "updates": {"notes": suggested}},
                summary_md=f"Strategy adjustment for {proposal.instrument}: {suggested}",
            )
            create_hud_card(
                session,
                user.id,
                "approval_request",
                {"approval_id": approval.id, "summary": approval.summary_md},
                priority=85,
            )
            event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "update_strategy"})

    if request.action_type == "devmode_apply_patch":
        payload = request.action_payload_json or {}
        patch_id = str(payload.get("patch_id") or "").strip()
        if patch_id:
            safe_payload = SafeApplyRequest(
                patch_id=patch_id,
                run_tests=bool(payload.get("run_tests", True)),
                test_selector=payload.get("test_selector"),
                restart_services=bool(payload.get("restart_services", True)),
            )
            safe_result = devops.apply_patch_safe(safe_payload, session=session, user=user)
            payload["safe_apply"] = safe_result.model_dump()
            request.action_payload_json = payload
            session.add(request)

    if request.action_type == "pc_control_action":
        payload = governance.read_action_intent_payload(session, request)
        fallback_was_active = is_pc_control_fallback_active(session, user.id)
        try:
            action_result = execute_pc_control_action(
                session,
                user,
                payload,
                source=f"/approvals/{approval_id}/approve",
            )
        except Exception:
            record_pc_control_execution_result(session, user.id, success=False)
            raise
        action_status = str(action_result.get("status") or "executed").strip().lower()
        fallback_snapshot = record_pc_control_execution_result(
            session,
            user.id,
            success=action_status in {"executed", "ok"},
        )
        fallback_recovered = bool(fallback_was_active) and not bool(fallback_snapshot.get("fallback_active"))
        execution_feedback = {
            "kind": "pc_control_action",
            "status": str(action_result.get("status") or "executed"),
            "action": str(payload.get("action") or ""),
            "fallback_recovered": fallback_recovered,
            "fallback_active": bool(fallback_snapshot.get("fallback_active")),
        }
        detail = f"{str(payload.get('action') or '').strip() or 'action'} -> {str(action_result.get('status') or 'executed')}"
        if fallback_recovered:
            detail = f"{detail}; fallback recovered"
        create_hud_card(
            session,
            user.id,
            "pc_control_action",
            {
                "status": str(action_result.get("status") or "executed"),
                "action": str(payload.get("action") or ""),
                "title": "PC action executed",
                "detail": detail,
                "fallback_recovered": fallback_recovered,
            },
            priority=78,
        )
        event_bus.publish(
            "pc_control_update",
            {
                "status": str(action_result.get("status") or "executed"),
                "action": str(payload.get("action") or ""),
                "fallback_recovered": fallback_recovered,
            },
        )

    if request.action_type == "pc_control_plan":
        payload = governance.read_action_intent_payload(session, request)
        fallback_was_active = is_pc_control_fallback_active(session, user.id)
        try:
            plan_result = execute_pc_control_plan(
                session,
                user,
                payload,
                source=f"/approvals/{approval_id}/approve",
            )
        except Exception:
            record_pc_control_execution_result(session, user.id, success=False)
            raise
        plan_status = str(plan_result.get("status") or "executed").strip().lower()
        fallback_snapshot = record_pc_control_execution_result(
            session,
            user.id,
            success=plan_status in {"executed", "ok"},
        )
        fallback_recovered = bool(fallback_was_active) and not bool(fallback_snapshot.get("fallback_active"))
        execution_feedback = {
            "kind": "pc_control_plan",
            "status": str(plan_result.get("status") or "executed"),
            "action": "plan",
            "steps": len(plan_result.get("steps") or []),
            "fallback_recovered": fallback_recovered,
            "fallback_active": bool(fallback_snapshot.get("fallback_active")),
        }
        detail = f"steps={len(plan_result.get('steps') or [])}, status={plan_result.get('status')}"
        if fallback_recovered:
            detail = f"{detail}; fallback recovered"
        create_hud_card(
            session,
            user.id,
            "pc_control_action",
            {
                "status": str(plan_result.get("status") or "executed"),
                "action": "plan",
                "title": "PC plan executed",
                "detail": detail,
                "fallback_recovered": fallback_recovered,
            },
            priority=78,
        )
        event_bus.publish(
            "pc_control_update",
            {
                "status": str(plan_result.get("status") or "executed"),
                "action": "plan",
                "steps": len(plan_result.get("steps") or []),
                "fallback_recovered": fallback_recovered,
            },
        )

    if request.task_id and os.getenv("JARVIS_DISABLE_CELERY", "false").lower() != "true":
        from ..celery_app import celery_app

        celery_app.send_task("worker.execute_plan", args=[request.task_id])
    _log_approval_compliance(
        session,
        user.id,
        "approval_execution_succeeded",
        request,
        path=f"/approvals/{approval_id}/approve",
        method="POST",
        extra={"execution_status": "executed"},
    )
    return _approval_response(request, execution_feedback=execution_feedback)


@router.post("/{approval_id}/reject", response_model=ApprovalRequestRead)
def reject_request(
    approval_id: int,
    payload: ApprovalDecision,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if not user:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "approvals:write")
        user = _resolve_device_user(session, device_token)
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    request = session.get(models.ApprovalRequest, approval_id)
    if not request or request.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Approval request not found")
    if request.status != models.ApprovalStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Approval is not pending")

    request.status = models.ApprovalStatus.REJECTED
    request.rejected_at = datetime.utcnow()
    session.add(request)
    if request.action_intent_id:
        governance.update_action_intent_status(session, request.action_intent_id, models.ActionIntentStatus.REJECTED)

    if request.task_id:
        task = session.get(models.Task, request.task_id)
        if task:
            task.report_md = (
                f"# Summary\nApproval rejected\n\n# Actions\n- {request.action_type}\n\n# Results\n"
                f"- Rejected by user\n\n# Recommendations\n{payload.reason or 'Revise and retry.'}"
            )
            session.add(task)
            run = (
                session.query(models.TaskRun)
                .filter(models.TaskRun.task_id == task.id)
                .order_by(models.TaskRun.id.desc())
                .first()
            )
            if run:
                run.status = models.TaskStatus.FAILED
                run.finished_at = datetime.utcnow()
                session.add(run)

    _log_approval_compliance(
        session,
        user.id,
        "approval_rejected",
        request,
        path=f"/approvals/{approval_id}/reject",
        method="POST",
        extra={"reason": payload.reason or "unspecified"},
    )
    if request.action_type == "send_email":
        learning.record_preference_adjustment(
            session,
            user.id,
            what_changed="email_draft",
            before="draft",
            after="rejected",
        )
        user_model.record_signal(
            session,
            user.id,
            "rejected_draft",
            {"draft_id": request.action_payload_json.get("draft_id")},
        )
        learning.record_approval_feedback(session, user.id, "send_email", "rejected")
    if request.action_type in {"schedule_event", "update_event"}:
        learning.record_approval_feedback(session, user.id, request.action_type, "rejected")
    if request.action_type == "update_tone_profile":
        learning.record_approval_feedback(session, user.id, "update_tone_profile", "rejected")
    if request.action_type == "execute_trade":
        payload_data = request.action_payload_json or {}
        proposal_id = payload_data.get("proposal_id")
        proposal = session.get(models.TradeProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            proposal.status = "rejected"
            proposal.updated_at = datetime.utcnow()
            session.add(proposal)
    if request.action_type == "apply_user_model":
        payload_data = request.action_payload_json or {}
        proposal_id = payload_data.get("proposal_id")
        proposal = session.get(models.UserModelProposal, proposal_id) if proposal_id else None
        if proposal and proposal.user_id == user.id:
            proposal.status = models.UserModelProposalStatus.REJECTED
            proposal.updated_at = datetime.utcnow()
            session.add(proposal)
    return _approval_response(request)


def _record_meeting_preference(
    session: Session,
    user: models.User,
    request: models.ApprovalRequest,
) -> None:
    payload = request.action_payload_json or {}
    options = payload.get("options", [])
    if not options:
        return
    selected = payload.get("selected_option", 0)
    try:
        selected_index = int(selected)
    except (TypeError, ValueError):
        selected_index = 0
    if selected_index <= 0 or selected_index >= len(options):
        return
    record_preference_adjustment(
        session,
        user.id,
        what_changed="meeting_time_choice",
        before="option_1",
        after=f"option_{selected_index + 1}",
    )


def _require_action_intent(
    session: Session,
    request: models.ApprovalRequest,
    status: models.ActionIntentStatus,
) -> None:
    try:
        governance.require_action_intent_for_approval(session, request, status)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


def _ensure_action_intent_linked(session: Session, request: models.ApprovalRequest) -> None:
    if not request.action_intent_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Approval request missing action intent")
    intent = session.get(models.ActionIntent, request.action_intent_id)
    if not intent:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Action intent not found")


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user




