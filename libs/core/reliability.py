from __future__ import annotations

import json
import os
import time
from datetime import datetime
from typing import Any, Callable, TypeVar

from . import approvals, models
from .database import SessionLocal

T = TypeVar("T")


def run_with_retry(
    operation: Callable[[], T],
    *,
    attempts: int | None = None,
    base_delay_seconds: float | None = None,
    max_delay_seconds: float | None = None,
) -> T:
    retry_attempts = attempts if attempts is not None else int(os.getenv("JARVIS_RETRY_ATTEMPTS", "3"))
    base_delay = base_delay_seconds if base_delay_seconds is not None else float(os.getenv("JARVIS_RETRY_BASE_SECONDS", "0.1"))
    max_delay = max_delay_seconds if max_delay_seconds is not None else float(os.getenv("JARVIS_RETRY_MAX_SECONDS", "0.5"))
    retry_attempts = max(1, int(retry_attempts))
    base_delay = max(0.0, float(base_delay))
    max_delay = max(0.0, float(max_delay))

    last_error: Exception | None = None
    for attempt in range(retry_attempts):
        try:
            return operation()
        except Exception as exc:  # noqa: BLE001
            last_error = exc
            if attempt >= retry_attempts - 1:
                raise
            delay = min(max_delay, base_delay * (2 ** attempt))
            if delay > 0:
                time.sleep(delay)
    if last_error:
        raise last_error
    raise RuntimeError("retry_failed_without_exception")


def record_dead_letter(
    *,
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
    error: Exception,
    path: str,
) -> None:
    redacted = approvals.redact_payload(payload)
    details = {
        "action_type": action_type,
        "error_type": type(error).__name__,
        "error": str(error),
        "payload": redacted,
    }
    with SessionLocal() as session:
        try:
            session.add(
                models.Incident(
                    title=f"dead_letter:{action_type}",
                    description=json.dumps(details, sort_keys=True, default=str),
                    created_at=datetime.utcnow(),
                )
            )
            session.add(
                models.AuditLog(
                    actor_id=user_id,
                    action=f"dead_letter:{action_type}:{json.dumps(redacted, sort_keys=True, default=str)}",
                    path=path,
                    method="DEADLTR",
                    created_at=datetime.utcnow(),
                )
            )
            session.commit()
        except Exception:  # noqa: BLE001
            session.rollback()

