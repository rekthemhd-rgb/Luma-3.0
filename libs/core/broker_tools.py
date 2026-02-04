from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Protocol
from uuid import uuid4


@dataclass
class BrokerOrder:
    order_id: str
    status: str
    payload: dict[str, Any]


@dataclass
class BrokerExecution:
    order_id: str
    status: str
    payload: dict[str, Any]


@dataclass
class BrokerPosition:
    instrument: str
    quantity: float
    realized_pnl: float
    average_price: float | None = None


@dataclass
class MarketDataQuote:
    ticker: str
    price: float | None
    source: str


class BrokerTool(Protocol):
    def prepare_order(self, payload: dict[str, Any]) -> BrokerOrder:
        ...

    def place_order(self, payload: dict[str, Any]) -> BrokerExecution:
        ...

    def get_positions(self) -> list[BrokerPosition]:
        ...

    def get_market_data(self, ticker: str) -> MarketDataQuote:
        ...


class PaperBrokerClient:
    def __init__(self) -> None:
        self._prepared: dict[str, dict[str, Any]] = {}

    def prepare_order(self, payload: dict[str, Any]) -> BrokerOrder:
        order_id = str(uuid4())
        self._prepared[order_id] = payload
        return BrokerOrder(order_id=order_id, status="prepared", payload=payload)

    def place_order(self, payload: dict[str, Any]) -> BrokerExecution:
        order_id = payload.get("order_id") or str(uuid4())
        return BrokerExecution(order_id=order_id, status="filled", payload=payload)

    def get_positions(self) -> list[BrokerPosition]:
        return []

    def get_market_data(self, ticker: str) -> MarketDataQuote:
        return MarketDataQuote(ticker=ticker, price=None, source="paper")


class IBKRPaperClient:
    live_enabled = False

    def __init__(
        self,
        executions: list[dict[str, Any]] | None = None,
        market_data_provider: Callable[[str], float | None] | None = None,
    ) -> None:
        self._executions = executions or []
        self._market_data_provider = market_data_provider

    def prepare_order(self, payload: dict[str, Any]) -> BrokerOrder:
        order_id = str(uuid4())
        return BrokerOrder(order_id=order_id, status="prepared", payload=payload)

    def place_order(self, payload: dict[str, Any]) -> BrokerExecution:
        if payload.get("live_enabled"):
            raise RuntimeError("Live trading disabled")
        if payload.get("paper") is False:
            raise RuntimeError("Paper trading only")
        order_id = payload.get("order_id") or str(uuid4())
        return BrokerExecution(order_id=order_id, status="filled", payload=payload)

    def get_positions(self) -> list[BrokerPosition]:
        positions: dict[str, BrokerPosition] = {}
        for execution in self._executions:
            instrument = execution.get("instrument")
            if not instrument:
                continue
            side = (execution.get("side") or "").lower()
            size = float(execution.get("size") or 0)
            realized_pnl = float(execution.get("realized_pnl") or 0)
            position = positions.get(instrument)
            if not position:
                position = BrokerPosition(instrument=instrument, quantity=0.0, realized_pnl=0.0)
                positions[instrument] = position
            if side == "sell":
                position.quantity -= size
            else:
                position.quantity += size
            position.realized_pnl += realized_pnl
        return list(positions.values())

    def get_market_data(self, ticker: str) -> MarketDataQuote:
        price = self._market_data_provider(ticker) if self._market_data_provider else None
        return MarketDataQuote(ticker=ticker, price=price, source="ibkr_paper")
