from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .finance_tools import PriceBar


@dataclass
class StrategySignal:
    side: str
    thesis: str
    entry: str
    stop: str
    target: str
    invalidation: str
    confidence: float


def generate_signal(
    strategy: str,
    bars: list[PriceBar],
    risk_profile: dict[str, Any] | None = None,
) -> StrategySignal:
    if len(bars) < 3:
        raise ValueError("Not enough market data for strategy")
    risk_profile = risk_profile or {}
    strategy = strategy.lower()
    if strategy == "trend_following":
        return _trend_following_signal(bars, risk_profile)
    if strategy == "breakout":
        return _breakout_signal(bars, risk_profile)
    if strategy == "mean_reversion":
        return _mean_reversion_signal(bars, risk_profile)
    raise ValueError("Unknown strategy")


def _trend_following_signal(bars: list[PriceBar], risk_profile: dict[str, Any]) -> StrategySignal:
    last_close = bars[-1].close
    prev_close = bars[-2].close
    direction = "buy" if last_close >= prev_close else "sell"
    direction_label = "higher highs" if direction == "buy" else "lower lows"
    confidence = min(0.8, max(0.55, risk_profile.get("confidence_bias", 0.65)))
    entry = f"Enter {direction} near {last_close:.2f} on trend continuation."
    stop = f"Stop below {bars[-2].low:.2f}." if direction == "buy" else f"Stop above {bars[-2].high:.2f}."
    target = f"Target {last_close * (1.05 if direction == 'buy' else 0.95):.2f}."
    invalidation = "Trend breaks with close beyond prior swing."
    thesis = f"Trend following based on {direction_label} in recent sessions."
    return StrategySignal(
        side=direction,
        thesis=thesis,
        entry=entry,
        stop=stop,
        target=target,
        invalidation=invalidation,
        confidence=confidence,
    )


def _breakout_signal(bars: list[PriceBar], risk_profile: dict[str, Any]) -> StrategySignal:
    last_close = bars[-1].close
    recent_high = max(bar.high for bar in bars[-5:])
    recent_low = min(bar.low for bar in bars[-5:])
    direction = "buy" if last_close >= recent_high else "sell"
    confidence = min(0.75, max(0.5, risk_profile.get("confidence_bias", 0.6)))
    entry = (
        f"Buy on breakout above {recent_high:.2f}."
        if direction == "buy"
        else f"Sell on breakdown below {recent_low:.2f}."
    )
    stop = f"Stop below {recent_low:.2f}." if direction == "buy" else f"Stop above {recent_high:.2f}."
    target = f"Target {last_close * (1.06 if direction == 'buy' else 0.94):.2f}."
    invalidation = "Breakout fails with close back inside range."
    thesis = "Breakout strategy targeting range expansion beyond recent highs/lows."
    return StrategySignal(
        side=direction,
        thesis=thesis,
        entry=entry,
        stop=stop,
        target=target,
        invalidation=invalidation,
        confidence=confidence,
    )


def _mean_reversion_signal(bars: list[PriceBar], risk_profile: dict[str, Any]) -> StrategySignal:
    last_close = bars[-1].close
    avg_close = sum(bar.close for bar in bars[-5:]) / 5
    direction = "buy" if last_close < avg_close else "sell"
    confidence = min(0.7, max(0.45, risk_profile.get("confidence_bias", 0.55)))
    entry = (
        f"Buy as price mean-reverts toward {avg_close:.2f}."
        if direction == "buy"
        else f"Sell as price mean-reverts toward {avg_close:.2f}."
    )
    stop = f"Stop below {min(bar.low for bar in bars[-5:]):.2f}."
    target = f"Target {avg_close:.2f}."
    invalidation = "Price accelerates away from mean for two sessions."
    thesis = "Mean reversion based on divergence from short-term average."
    return StrategySignal(
        side=direction,
        thesis=thesis,
        entry=entry,
        stop=stop,
        target=target,
        invalidation=invalidation,
        confidence=confidence,
    )
