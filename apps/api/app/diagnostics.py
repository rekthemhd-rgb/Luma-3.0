from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from libs.core import models, privacy
from libs.core.maps import NullMapsProvider, get_maps_provider

from . import wakeword


def _database_health(session: Session) -> dict[str, Any]:
    try:
        session.execute(text("SELECT 1"))
    except Exception:
        return {"ok": False}
    return {"ok": True}


def _connector_google(session: Session, user_id: int) -> bool:
    return (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user_id, models.OAuthAccount.provider == "google")
        .first()
        is not None
    )


def _connector_home_assistant(session: Session, user_id: int) -> bool:
    return (
        session.query(models.HomeAssistantConfig)
        .filter(models.HomeAssistantConfig.user_id == user_id)
        .first()
        is not None
    )


def _connector_broker(session: Session, user_id: int) -> bool:
    return (
        session.query(models.BrokerAccount)
        .filter(models.BrokerAccount.user_id == user_id)
        .first()
        is not None
    )


def _connector_alexa() -> bool:
    return bool(os.getenv("ALEXA_PROXY_URL") or os.getenv("ALEXA_SKILL_TOKEN"))


def _connector_maps() -> tuple[bool, str | None]:
    provider_name = (os.getenv("MAPS_PROVIDER", "null") or "null").lower()
    if provider_name == "null":
        return False, "null"
    try:
        provider = get_maps_provider(provider_name)
    except Exception:
        return False, provider_name
    if isinstance(provider, NullMapsProvider):
        return False, "null"
    return True, provider_name


def _device_token_summary(session: Session, user_id: int) -> dict[str, Any]:
    tokens = (
        session.query(models.DeviceToken)
        .join(models.Device, models.DeviceToken.device_id == models.Device.id)
        .filter(models.Device.user_id == user_id)
        .all()
    )
    devices = {token.device_id for token in tokens}
    return {"count": len(tokens), "devices": len(devices)}


def _rate_limit_status() -> dict[str, Any]:
    backend = os.getenv("RATE_LIMIT_BACKEND", "redis").lower()
    enabled = backend not in {"disabled", "off", "none"}
    return {"enabled": enabled, "backend": backend}


def _retention_status(session: Session, user_id: int) -> dict[str, Any]:
    policy = privacy.get_or_create_policy(session, user_id)
    return {
        "active": policy.auto_purge_enabled,
        "auto_purge_enabled": policy.auto_purge_enabled,
        "retention_days_transcripts": policy.retention_days_transcripts,
        "retention_days_summaries": policy.retention_days_summaries,
        "retention_days_vision_observations": policy.retention_days_vision_observations,
        "retention_days_vision_snapshots": policy.retention_days_vision_snapshots,
    }


def _wakeword_status(session: Session, user_id: int) -> dict[str, Any]:
    wakeword.close_expired_wake_windows(session, user_id=user_id)
    windows = (
        session.query(models.WakewordWindow)
        .filter(models.WakewordWindow.user_id == user_id)
        .order_by(models.WakewordWindow.wake_at.desc())
        .all()
    )
    return {
        "window_seconds": wakeword.WAKE_WINDOW_SECONDS,
        "devices": wakeword.summarize_wakeword_windows(windows),
    }


def build_diagnostics(session: Session, user: models.User) -> dict[str, Any]:
    maps_configured, maps_provider = _connector_maps()
    connectors = {
        "google": _connector_google(session, user.id),
        "home_assistant": _connector_home_assistant(session, user.id),
        "alexa": _connector_alexa(),
        "maps": maps_configured,
        "broker": _connector_broker(session, user.id),
    }
    missing = [name for name, configured in connectors.items() if not configured]
    diagnostics = {
        "generated_at": datetime.utcnow().isoformat(),
        "service_health": {
            "api": "ok",
            "database": _database_health(session),
        },
        "connectors": {**connectors, "maps_provider": maps_provider},
        "missing": missing,
        "device_tokens": _device_token_summary(session, user.id),
        "rate_limiting": _rate_limit_status(),
        "retention": _retention_status(session, user.id),
        "wakeword": _wakeword_status(session, user.id),
    }
    return diagnostics


def summarize_diagnostics(report: dict[str, Any], language: str) -> str:
    missing = report.get("missing", [])
    connectors = report.get("connectors", {})
    rate_limit = report.get("rate_limiting", {})
    retention = report.get("retention", {})
    device_tokens = report.get("device_tokens", {})
    maps_provider = connectors.get("maps_provider")

    if language == "de":
        missing_text = "nichts" if not missing else ", ".join(missing)
        return (
            "Systemstatus: "+
            f"Fehlend: {missing_text}. "
            f"Maps: {maps_provider or 'unbekannt'}. "
            f"Geräte-Tokens: {device_tokens.get('count', 0)}. "
            f"Rate-Limit: {'aktiv' if rate_limit.get('enabled') else 'aus'}. "
            f"Retention: {'aktiv' if retention.get('active') else 'aus'}."
        )

    missing_text = "none" if not missing else ", ".join(missing)
    return (
        "System status: "
        f"Missing: {missing_text}. "
        f"Maps: {maps_provider or 'unknown'}. "
        f"Device tokens: {device_tokens.get('count', 0)}. "
        f"Rate limit: {'on' if rate_limit.get('enabled') else 'off'}. "
        f"Retention: {'on' if retention.get('active') else 'off'}."
    )
