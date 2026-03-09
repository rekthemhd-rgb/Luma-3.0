from __future__ import annotations

import os

from sqlalchemy.orm import Session

from libs.core import models

_RUNTIME_ENV_PREFIX = "runtime_env:"


def runtime_env_setting_key(name: str) -> str:
    return f"{_RUNTIME_ENV_PREFIX}{str(name or '').strip()}"


def get_runtime_env_override(session: Session, name: str) -> str | None:
    key = runtime_env_setting_key(name)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row:
        return None
    value = str(row.value or "").strip()
    return value or None


def set_runtime_env_override(session: Session, name: str, value: str) -> None:
    key = runtime_env_setting_key(name)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    payload = str(value or "").strip()
    if row:
        row.value = payload
        session.add(row)
        return
    session.add(models.Setting(key=key, value=payload))


def clear_runtime_env_override(session: Session, name: str) -> bool:
    key = runtime_env_setting_key(name)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row:
        return False
    session.delete(row)
    return True


def runtime_bool(session: Session, name: str, default: bool) -> bool:
    raw = get_runtime_env_override(session, name)
    if raw is None:
        raw = os.getenv(name)
    if raw is None:
        return bool(default)
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def runtime_int(session: Session, name: str, default: int, *, min_value: int = 0, max_value: int = 10_000) -> int:
    raw = get_runtime_env_override(session, name)
    if raw is None:
        raw = os.getenv(name)
    if raw is None:
        return int(default)
    try:
        value = int(str(raw).strip())
    except Exception:
        return int(default)
    return max(min_value, min(max_value, value))


def runtime_float(
    session: Session,
    name: str,
    default: float,
    *,
    min_value: float = -1.0,
    max_value: float = 1.0,
) -> float:
    raw = get_runtime_env_override(session, name)
    if raw is None:
        raw = os.getenv(name)
    if raw is None:
        return float(default)
    try:
        value = float(str(raw).strip())
    except Exception:
        return float(default)
    return max(min_value, min(max_value, value))
