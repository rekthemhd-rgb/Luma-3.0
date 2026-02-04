from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .maps import MapsProvider, RouteEstimate


@dataclass
class DeparturePlan:
    leave_at: datetime
    eta_minutes: int
    buffer_minutes: int
    mode: str
    summary: str | None = None


def plan_departure(
    provider: MapsProvider,
    origin: str,
    destination: str,
    mode: str,
    depart_at: datetime,
    buffer_minutes: int = 10,
) -> DeparturePlan:
    estimate: RouteEstimate = provider.eta(origin, destination, mode, depart_at)
    total_minutes = estimate.duration_minutes + max(buffer_minutes, 0)
    leave_at = depart_at - timedelta(minutes=total_minutes)
    return DeparturePlan(
        leave_at=leave_at,
        eta_minutes=estimate.duration_minutes,
        buffer_minutes=buffer_minutes,
        mode=mode,
        summary=estimate.summary,
    )
