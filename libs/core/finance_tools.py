from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx


@dataclass
class PriceBar:
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float


class FinanceTool(Protocol):
    def prices(self, ticker: str, range: str) -> list[PriceBar]:
        ...


class StooqFinanceClient:
    def prices(self, ticker: str, range: str) -> list[PriceBar]:
        symbol = ticker.lower()
        if "." not in symbol:
            symbol = f"{symbol}.us"
        response = httpx.get(
            "https://stooq.com/q/d/l/",
            params={"s": symbol, "i": "d"},
            timeout=10,
        )
        response.raise_for_status()
        lines = response.text.strip().splitlines()
        if len(lines) <= 1:
            return []
        bars = []
        for row in lines[1:]:
            date, open_p, high, low, close, volume = row.split(",")
            bars.append(
                PriceBar(
                    date=date,
                    open=float(open_p),
                    high=float(high),
                    low=float(low),
                    close=float(close),
                    volume=float(volume),
                )
            )
        return bars
