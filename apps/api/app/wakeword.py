from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from sqlalchemy.orm import Session

from libs.core import models

WAKE_WINDOW_SECONDS = 15


def _build_window_query(
    session: Session,
    *,
    user_id: int,
    device_id: int | None,
    session_id: int | None,
):
    query = session.query(models.WakewordWindow).filter(models.WakewordWindow.user_id == user_id)
    if device_id is None and session_id is None:
        return query.filter(
            models.WakewordWindow.device_id.is_(None),
            models.WakewordWindow.session_id.is_(None),
        )
    if device_id is not None:
        query = query.filter(models.WakewordWindow.device_id == device_id)
    if session_id is not None:
        query = query.filter(models.WakewordWindow.session_id == session_id)
    return query


def close_expired_wake_windows(session: Session, *, user_id: int, now: datetime | None = None) -> int:
    now = now or datetime.utcnow()
    expired = (
        session.query(models.WakewordWindow)
        .filter(
            models.WakewordWindow.user_id == user_id,
            models.WakewordWindow.status == models.WakewordWindowStatus.OPEN,
            models.WakewordWindow.expires_at < now,
        )
        .all()
    )
    for window in expired:
        window.status = models.WakewordWindowStatus.MISSED
        session.add(window)
    return len(expired)


def open_wake_window(
    session: Session,
    *,
    user_id: int,
    device_id: int | None = None,
    session_id: int | None = None,
    now: datetime | None = None,
) -> models.WakewordWindow:
    now = now or datetime.utcnow()
    close_expired_wake_windows(session, user_id=user_id, now=now)
    active = (
        _build_window_query(session, user_id=user_id, device_id=device_id, session_id=session_id)
        .filter(models.WakewordWindow.status == models.WakewordWindowStatus.OPEN)
        .all()
    )
    for window in active:
        window.status = models.WakewordWindowStatus.MISSED
        session.add(window)

    window = models.WakewordWindow(
        user_id=user_id,
        device_id=device_id,
        session_id=session_id,
        wake_at=now,
        expires_at=now + timedelta(seconds=WAKE_WINDOW_SECONDS),
        status=models.WakewordWindowStatus.OPEN,
        created_at=now,
    )
    session.add(window)
    return window


def find_active_wake_window(
    session: Session,
    *,
    user_id: int,
    device_id: int | None = None,
    session_id: int | None = None,
    now: datetime | None = None,
) -> models.WakewordWindow | None:
    now = now or datetime.utcnow()
    close_expired_wake_windows(session, user_id=user_id, now=now)
    return (
        _build_window_query(session, user_id=user_id, device_id=device_id, session_id=session_id)
        .filter(
            models.WakewordWindow.status == models.WakewordWindowStatus.OPEN,
            models.WakewordWindow.expires_at >= now,
        )
        .order_by(models.WakewordWindow.wake_at.desc())
        .first()
    )


def register_command(
    session: Session,
    window: models.WakewordWindow,
    *,
    command_at: datetime | None = None,
) -> None:
    command_at = command_at or datetime.utcnow()
    window.command_at = command_at
    window.status = models.WakewordWindowStatus.COMMAND
    session.add(window)


def cancel_window(
    session: Session,
    *,
    user_id: int,
    device_id: int | None = None,
    session_id: int | None = None,
    now: datetime | None = None,
) -> models.WakewordWindow | None:
    now = now or datetime.utcnow()
    window = find_active_wake_window(
        session,
        user_id=user_id,
        device_id=device_id,
        session_id=session_id,
        now=now,
    )
    if not window:
        return None
    window.cancel_at = now
    window.status = models.WakewordWindowStatus.CANCELED
    session.add(window)
    return window


def summarize_wakeword_windows(
    windows: Iterable[models.WakewordWindow],
) -> list[dict[str, object]]:
    grouped: dict[str, list[models.WakewordWindow]] = {}
    for window in windows:
        key = str(window.device_id) if window.device_id is not None else "unknown"
        grouped.setdefault(key, []).append(window)

    summaries = []
    for key, items in grouped.items():
        latencies = [
            (window.command_at - window.wake_at).total_seconds() * 1000
            for window in items
            if window.command_at
        ]
        summaries.append(
            {
                "device_id": None if key == "unknown" else int(key),
                "wake_events": len(items),
                "misses": sum(1 for window in items if window.status == models.WakewordWindowStatus.MISSED),
                "false_positives": sum(
                    1 for window in items if window.status == models.WakewordWindowStatus.CANCELED
                ),
                "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
                "active_windows": sum(
                    1 for window in items if window.status == models.WakewordWindowStatus.OPEN
                ),
            }
        )
    return summaries
