from __future__ import annotations

import json
import os
import time
import math
from typing import Any

from sqlalchemy.orm import Session

from libs.core import models


def _window_seconds() -> int:
    return max(60, min(86_400, int(os.getenv("PC_CONTROL_FALLBACK_WINDOW_SECONDS", "900"))))


def _failure_threshold() -> int:
    return max(1, min(100, int(os.getenv("PC_CONTROL_FALLBACK_FAILURE_THRESHOLD", "3"))))


def _lock_seconds() -> int:
    return max(60, min(86_400, int(os.getenv("PC_CONTROL_FALLBACK_LOCK_SECONDS", "900"))))


def _lock_multiplier() -> float:
    return max(1.0, min(4.0, float(os.getenv("PC_CONTROL_FALLBACK_LOCK_MULTIPLIER", "2.0"))))


def _max_lock_seconds() -> int:
    return max(60, min(86_400, int(os.getenv("PC_CONTROL_FALLBACK_MAX_LOCK_SECONDS", "14400"))))


def _decay_seconds() -> int:
    return max(60, min(604_800, int(os.getenv("PC_CONTROL_FALLBACK_DECAY_SECONDS", "1800"))))


def _probe_recover_successes() -> int:
    return max(1, min(100, int(os.getenv("PC_CONTROL_FALLBACK_PROBE_RECOVER_SUCCESSES", "3"))))


def _lock_seconds_for_level(lock_level: int) -> int:
    if lock_level <= 0:
        return 0
    base_lock_seconds = _lock_seconds()
    max_lock_seconds = _max_lock_seconds()
    lock_multiplier = _lock_multiplier()
    multiplier_power = max(0, int(lock_level) - 1)
    scaled = int(base_lock_seconds * math.pow(lock_multiplier, multiplier_power))
    return max(60, min(max_lock_seconds, scaled))


def _state_key(user_id: int) -> str:
    return f"pc_control_exec_health:{int(user_id)}"


def _load_state(session: Session, user_id: int) -> tuple[models.Setting | None, dict[str, Any]]:
    row = session.query(models.Setting).filter(models.Setting.key == _state_key(user_id)).first()
    parsed: dict[str, Any] = {"failures": [], "lock_until": 0, "lock_level": 0, "success_streak": 0}
    if row and row.value:
        try:
            data = json.loads(row.value)
            if isinstance(data, dict):
                parsed["failures"] = data.get("failures") if isinstance(data.get("failures"), list) else []
                parsed["lock_until"] = int(data.get("lock_until", 0) or 0)
                parsed["lock_level"] = int(data.get("lock_level", 0) or 0)
                parsed["success_streak"] = int(data.get("success_streak", 0) or 0)
        except Exception:
            pass
    return row, parsed


def _normalized_state(state: dict[str, Any]) -> dict[str, Any]:
    now_ts = int(time.time())
    window = _window_seconds()
    failures: list[int] = []
    for raw_item in (state.get("failures") or []):
        try:
            item = int(raw_item)
        except Exception:
            continue
        if item > (now_ts - window):
            failures.append(item)
    lock_until = int(state.get("lock_until", 0) or 0)
    lock_level = max(0, int(state.get("lock_level", 0) or 0))
    success_streak = max(0, int(state.get("success_streak", 0) or 0))
    last_failure_ts = max(failures) if failures else 0
    decay_seconds = _decay_seconds()
    if lock_level > 0 and decay_seconds > 0 and last_failure_ts > 0:
        quiet_seconds = max(0, now_ts - last_failure_ts)
        decay_steps = int(quiet_seconds // decay_seconds)
        if decay_steps > 0:
            lock_level = max(0, lock_level - decay_steps)
    if lock_until <= now_ts and not failures:
        lock_level = 0
    return {
        "failures": failures,
        "lock_until": lock_until,
        "lock_level": lock_level,
        "success_streak": success_streak,
        "last_failure_ts": last_failure_ts,
        "decay_seconds": decay_seconds,
        "now_ts": now_ts,
    }


def is_pc_control_fallback_active(session: Session, user_id: int) -> bool:
    _, raw = _load_state(session, user_id)
    state = _normalized_state(raw)
    return int(state.get("lock_until", 0) or 0) > int(state.get("now_ts", 0))


def get_pc_control_fallback_snapshot(session: Session, user_id: int) -> dict[str, Any]:
    _, raw = _load_state(session, user_id)
    state = _normalized_state(raw)
    now_ts = int(state.get("now_ts", 0))
    failures = [int(item) for item in (state.get("failures") or [])]
    lock_until = int(state.get("lock_until", 0) or 0)
    lock_level = int(state.get("lock_level", 0) or 0)
    success_streak = int(state.get("success_streak", 0) or 0)
    last_failure_ts = int(state.get("last_failure_ts", 0) or 0)
    decay_seconds = int(state.get("decay_seconds", _decay_seconds()) or _decay_seconds())
    return {
        "fallback_active": lock_until > now_ts,
        "failure_count": len(failures),
        "failure_threshold": _failure_threshold(),
        "lock_until_unix": lock_until,
        "lock_remaining_seconds": max(0, lock_until - now_ts),
        "lock_level": lock_level,
        "lock_seconds_at_level": _lock_seconds_for_level(lock_level),
        "last_failure_unix": last_failure_ts,
        "decay_seconds": decay_seconds,
        "probe_success_streak": success_streak,
        "probe_recover_successes": _probe_recover_successes(),
    }


def record_pc_control_execution_result(
    session: Session,
    user_id: int,
    *,
    success: bool,
) -> dict[str, Any]:
    row, raw = _load_state(session, user_id)
    state = _normalized_state(raw)
    now_ts = int(state.get("now_ts", 0))
    threshold = _failure_threshold()

    failures = [int(item) for item in (state.get("failures") or [])]
    lock_until = int(state.get("lock_until", 0) or 0)
    lock_level = max(0, int(state.get("lock_level", 0) or 0))
    success_streak = max(0, int(state.get("success_streak", 0) or 0))
    applied_lock_seconds = 0
    if success:
        # Successful execution clears active lock and failure pressure.
        failures = []
        lock_until = 0
        lock_level = 0
        success_streak = min(10_000, success_streak + 1)
    else:
        success_streak = 0
        failures.append(now_ts)
        if len(failures) >= threshold:
            lock_level = min(6, lock_level + 1)
            applied_lock_seconds = _lock_seconds_for_level(lock_level)
            lock_until = max(lock_until, now_ts + applied_lock_seconds)

    encoded = json.dumps(
        {
            "failures": failures,
            "lock_until": int(lock_until),
            "lock_level": int(lock_level),
            "success_streak": int(success_streak),
        },
        separators=(",", ":"),
        ensure_ascii=True,
    )
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=_state_key(user_id), value=encoded))
    return {
        "fallback_active": lock_until > now_ts,
        "failure_count": len(failures),
        "lock_until": int(lock_until),
        "lock_remaining_seconds": max(0, int(lock_until) - now_ts),
        "threshold": threshold,
        "lock_level": int(lock_level),
        "applied_lock_seconds": int(applied_lock_seconds),
        "decay_seconds": _decay_seconds(),
        "probe_success_streak": int(success_streak),
        "probe_recover_successes": _probe_recover_successes(),
    }


def record_pc_control_probe_result(
    session: Session,
    user_id: int,
    *,
    success: bool,
) -> dict[str, Any]:
    row, raw = _load_state(session, user_id)
    state = _normalized_state(raw)
    now_ts = int(state.get("now_ts", 0))
    failures = [int(item) for item in (state.get("failures") or [])]
    lock_until = int(state.get("lock_until", 0) or 0)
    lock_level = max(0, int(state.get("lock_level", 0) or 0))
    success_streak = max(0, int(state.get("success_streak", 0) or 0))
    recover_threshold = _probe_recover_successes()
    recovered = False

    if success:
        success_streak = min(10_000, success_streak + 1)
        if lock_until > now_ts and success_streak >= recover_threshold:
            failures = []
            lock_until = 0
            lock_level = 0
            recovered = True
    else:
        success_streak = 0

    encoded = json.dumps(
        {
            "failures": failures,
            "lock_until": int(lock_until),
            "lock_level": int(lock_level),
            "success_streak": int(success_streak),
        },
        separators=(",", ":"),
        ensure_ascii=True,
    )
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=_state_key(user_id), value=encoded))
    snapshot = get_pc_control_fallback_snapshot(session, user_id)
    snapshot["probe_recovered"] = recovered
    return snapshot


def reset_pc_control_fallback_state(session: Session, user_id: int) -> dict[str, Any]:
    row = session.query(models.Setting).filter(models.Setting.key == _state_key(user_id)).first()
    if not row:
        return {"status": "not_found", "removed": False}
    session.delete(row)
    return {"status": "reset", "removed": True}
