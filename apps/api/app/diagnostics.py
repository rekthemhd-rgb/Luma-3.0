from __future__ import annotations

import os
import json
from datetime import datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from libs.core import models, privacy
from libs.core.maps import NullMapsProvider, get_maps_provider

from . import wakeword
from .pc_control_fallback import get_pc_control_fallback_snapshot, record_pc_control_probe_result
from .runtime_overrides import runtime_bool, runtime_float, runtime_int

HIGH_RISK_ACTIONS = {
    "execute_trade",
    "delete_data",
    "deploy",
    "rollback",
    "self_update_deploy",
    "self_update_rollback",
    "devmode_apply_patch",
    "devops_apply_patch_safe",
}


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


def _clarification_bias_snapshot(session: Session, user_id: int) -> dict[str, Any]:
    key = f"assistant_clarification_stats:{int(user_id)}"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    stats: dict[str, int] = {}
    if row and row.value:
        try:
            parsed = json.loads(row.value)
            if isinstance(parsed, dict):
                for raw_key, raw_value in parsed.items():
                    norm_key = str(raw_key or "").strip().lower()
                    if not norm_key:
                        continue
                    stats[norm_key] = int(raw_value or 0)
        except Exception:
            stats = {}
    total = sum(max(0, int(value or 0)) for value in stats.values())
    uncertain = int(stats.get("uncertain_followup", 0) or 0)
    task_like = int(stats.get("task_followup", 0) or 0)
    generic = int(stats.get("generic", 0) or 0)
    top_kind = max(stats.items(), key=lambda item: item[1])[0] if stats else None
    uncertain_share = round((uncertain / float(total)), 3) if total > 0 else 0.0
    bias_active = False
    if total >= 6 and (uncertain >= 3 or (uncertain + task_like + generic) >= 6):
        bias_active = True
    if generic >= 8:
        bias_active = True
    return {
        "clarification_signals_total": total,
        "clarification_uncertain_followup": uncertain,
        "clarification_task_followup": task_like,
        "clarification_generic": generic,
        "clarification_uncertain_share": uncertain_share,
        "clarification_bias_active": bias_active,
        "clarification_top_kind": top_kind,
    }


def _implicit_policy_daily_snapshot(session: Session, user_id: int) -> dict[str, int]:
    prefix = f"assistant_implicit_policy_daily:{int(user_id)}:"
    rows = session.query(models.Setting).filter(models.Setting.key.like(f"{prefix}%")).all()
    today = datetime.utcnow().date().isoformat()
    summary = {
        "implicit_policy_ask_forced_24h": 0,
        "implicit_policy_off_blocked_24h": 0,
        "implicit_policy_uncertain_forced_ask_24h": 0,
        "implicit_policy_adaptive_forced_ask_24h": 0,
    }
    for row in rows:
        if not row.value:
            continue
        try:
            payload = json.loads(row.value)
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        bucket = payload.get(today)
        if not isinstance(bucket, dict):
            continue
        summary["implicit_policy_ask_forced_24h"] += int(bucket.get("ask_forced", 0) or 0)
        summary["implicit_policy_off_blocked_24h"] += int(bucket.get("off_blocked", 0) or 0)
        summary["implicit_policy_uncertain_forced_ask_24h"] += int(bucket.get("uncertain_forced_ask", 0) or 0)
        summary["implicit_policy_adaptive_forced_ask_24h"] += int(bucket.get("adaptive_forced_ask", 0) or 0)
    return summary


def _adaptive_policy_config_snapshot(session: Session) -> dict[str, Any]:
    return {
        "adaptive_policy_enabled": runtime_bool(session, "JARVIS_ADAPTIVE_POLICY_ENABLED", True),
        "adaptive_policy_delta_threshold": runtime_float(session, "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD", -0.1),
        "adaptive_policy_relax_min_total": runtime_int(session, "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_TOTAL", 6),
        "adaptive_policy_relax_min_success": runtime_int(session, "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SUCCESS", 6),
        "adaptive_policy_relax_max_failure": runtime_int(session, "JARVIS_ADAPTIVE_POLICY_RELAX_MAX_FAILURE", 1),
        "adaptive_policy_relax_min_score": runtime_int(session, "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SCORE", 5),
    }


def _adaptive_auto_review_snapshot(session: Session, user_id: int) -> dict[str, Any] | None:
    key = f"adaptive_policy_auto_review_last:{int(user_id)}"
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return None
    try:
        parsed = json.loads(row.value)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    return {
        "status": str(parsed.get("status") or "").strip().lower() or "unknown",
        "target_profile": str(parsed.get("target_profile") or "").strip().lower() or "unknown",
        "confidence": float(parsed.get("confidence") or 0.0),
        "auto_apply_enabled": bool(parsed.get("auto_apply_enabled")),
        "applied_keys": int(parsed.get("applied_keys") or 0),
        "reason": str(parsed.get("reason") or ""),
        "reviewed_at": str(parsed.get("reviewed_at") or ""),
    }


def _pc_control_status() -> dict[str, Any]:
    agent_url = str(os.getenv("PC_CONTROL_AGENT_URL", "")).strip().rstrip("/")
    agent_token = str(os.getenv("PC_CONTROL_AGENT_TOKEN", "")).strip()
    configured = bool(agent_url and agent_token)
    allowed_actions_raw = str(os.getenv("PC_CONTROL_PLAN_ALLOWED_ACTIONS", "open_url,wait,hotkey,move,click,type")).strip()
    allowed_actions = sorted({item.strip().lower() for item in allowed_actions_raw.split(",") if item.strip()})
    max_steps = max(1, min(100, int(os.getenv("PC_CONTROL_PLAN_MAX_STEPS", "25"))))
    rate_window_seconds = max(1, min(3600, int(os.getenv("PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS", "60"))))
    rate_limit_count = max(1, min(500, int(os.getenv("PC_CONTROL_RATE_LIMIT_COUNT", "20"))))
    daily_max_requests = max(1, min(5000, int(os.getenv("PC_CONTROL_DAILY_MAX_REQUESTS", "120"))))
    status_payload = {
        "configured": configured,
        "agent_url": agent_url if configured else None,
        "agent_reachable": None,
        "agent_status_code": None,
        "agent_error": None,
        "plan_allowed_actions": allowed_actions,
        "plan_max_steps": max_steps,
        "request_rate_window_seconds": rate_window_seconds,
        "request_rate_limit_count": rate_limit_count,
        "daily_max_requests": daily_max_requests,
    }
    if not configured:
        return status_payload

    headers = {"X-Agent-Token": agent_token}
    try:
        response = httpx.get(f"{agent_url}/health", headers=headers, timeout=2.0)
        status_payload["agent_status_code"] = int(response.status_code)
        status_payload["agent_reachable"] = response.status_code == 200
        if response.status_code != 200:
            status_payload["agent_error"] = f"health_status_{response.status_code}"
    except Exception as exc:  # noqa: BLE001
        status_payload["agent_reachable"] = False
        status_payload["agent_error"] = f"health_exception:{exc}"
    return status_payload


def _pc_control_with_fallback(session: Session, user_id: int) -> dict[str, Any]:
    base = _pc_control_status()
    if bool(base.get("configured")) and base.get("agent_reachable") is not None:
        base["fallback"] = record_pc_control_probe_result(
            session,
            user_id,
            success=bool(base.get("agent_reachable")),
        )
    else:
        base["fallback"] = get_pc_control_fallback_snapshot(session, user_id)
    return base


def _readiness_kpis(
    session: Session,
    user_id: int,
    *,
    pc_control: dict[str, Any] | None = None,
    window_hours: int = 24,
) -> dict[str, Any]:
    start = datetime.utcnow() - timedelta(hours=window_hours)
    auto_actions = (
        session.query(models.AuditLog)
        .filter(
            models.AuditLog.actor_id == user_id,
            models.AuditLog.created_at >= start,
            models.AuditLog.action.like("autonomy_l2_action:%"),
        )
        .count()
    )
    interactions = (
        session.query(models.AuditLog)
        .filter(
            models.AuditLog.actor_id == user_id,
            models.AuditLog.created_at >= start,
            models.AuditLog.path.in_(["/assistant/command", "/assistant/voice"]),
        )
        .count()
    )
    failed_actions = (
        session.query(models.AuditLog)
        .filter(
            models.AuditLog.actor_id == user_id,
            models.AuditLog.created_at >= start,
            (
                models.AuditLog.action.like("dead_letter:%")
                | models.AuditLog.action.like("undo_failed:%")
            ),
        )
        .count()
    )
    low_risk_fast_approvals = 0
    approved = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.created_at >= start,
            models.ApprovalRequest.status == models.ApprovalStatus.APPROVED,
            models.ApprovalRequest.approved_at.isnot(None),
        )
        .all()
    )
    for request in approved:
        if str(request.action_type or "").strip().lower() in HIGH_RISK_ACTIONS:
            continue
        delta = (request.approved_at - request.created_at).total_seconds()
        if delta <= 120:
            low_risk_fast_approvals += 1

    time_saved_minutes = int(auto_actions * 2)
    usage_rate_per_hour = round(interactions / float(window_hours), 2)
    unnecessary_question_rate = (
        round(low_risk_fast_approvals / interactions, 3) if interactions > 0 else 0.0
    )
    clarification = _clarification_bias_snapshot(session, user_id)
    implicit_policy_daily = _implicit_policy_daily_snapshot(session, user_id)
    adaptive_policy_cfg = _adaptive_policy_config_snapshot(session)
    fallback = ((pc_control or {}).get("fallback") or {}) if isinstance(pc_control, dict) else {}
    return {
        "window_hours": window_hours,
        "failed_actions": failed_actions,
        "unnecessary_questions": low_risk_fast_approvals,
        "time_saved_minutes": time_saved_minutes,
        "usage_rate_per_hour": usage_rate_per_hour,
        "usage_events": interactions,
        "unnecessary_question_rate": unnecessary_question_rate,
        **clarification,
        **implicit_policy_daily,
        **adaptive_policy_cfg,
        "pc_control_fallback_active": bool(fallback.get("fallback_active")),
        "pc_control_fallback_failure_count": int(fallback.get("failure_count") or 0),
        "pc_control_fallback_failure_threshold": int(fallback.get("failure_threshold") or 0),
        "pc_control_fallback_lock_level": int(fallback.get("lock_level") or 0),
        "pc_control_fallback_lock_remaining_seconds": int(fallback.get("lock_remaining_seconds") or 0),
    }


def _release_gates_from_kpis(kpis: dict[str, Any], pc_control: dict[str, Any]) -> dict[str, Any]:
    checks = [
        {
            "name": "failed_actions_zero",
            "passed": int(kpis.get("failed_actions") or 0) == 0,
            "details": "No dead-letter or undo_failed events in the last 24h.",
        },
        {
            "name": "unnecessary_questions_rate_lte_0_20",
            "passed": float(kpis.get("unnecessary_question_rate") or 0.0) <= 0.20,
            "details": "Fast-approved low-risk approvals should stay below 20% of interactions.",
        },
        {
            "name": "minimum_usage_events_gte_5",
            "passed": int(kpis.get("usage_events") or 0) >= 5,
            "details": "At least 5 interactions in the last 24h for representative signal.",
        },
        {
            "name": "pc_control_agent_reachable_if_configured",
            "passed": (not bool(pc_control.get("configured"))) or bool(pc_control.get("agent_reachable")),
            "details": "PC control agent health must be reachable when PC control is configured.",
        },
        {
            "name": "pc_control_fallback_inactive_if_configured",
            "passed": (not bool(pc_control.get("configured")))
            or (not bool((pc_control.get("fallback") or {}).get("fallback_active"))),
            "details": "PC control fallback lock should be inactive for autonomous operation.",
        },
    ]
    return {"pass": all(item["passed"] for item in checks), "checks": checks}


def _alerts_from_kpis(kpis: dict[str, Any], pc_control: dict[str, Any]) -> list[str]:
    alerts: list[str] = []
    if int(kpis.get("failed_actions") or 0) > 0:
        alerts.append("failed_actions_detected")
    if float(kpis.get("unnecessary_question_rate") or 0.0) > 0.20:
        alerts.append("clarification_overload")
    if int(kpis.get("usage_events") or 0) < 5:
        alerts.append("insufficient_activity_signal")
    if bool(kpis.get("clarification_bias_active")):
        alerts.append("adaptive_bias_active")
    if bool(pc_control.get("configured")) and not bool(pc_control.get("agent_reachable")):
        alerts.append("pc_control_agent_unreachable")
    if bool((pc_control.get("fallback") or {}).get("fallback_active")):
        alerts.append("pc_control_fallback_active")
    return alerts


def _adaptive_tuning_recommendation(kpis: dict[str, Any]) -> dict[str, Any]:
    enabled = bool(kpis.get("adaptive_policy_enabled"))
    current_delta = float(kpis.get("adaptive_policy_delta_threshold") or -0.1)
    adaptive_forced = int(kpis.get("implicit_policy_adaptive_forced_ask_24h") or 0)
    uncertain_forced = int(kpis.get("implicit_policy_uncertain_forced_ask_24h") or 0)
    unnecessary_rate = float(kpis.get("unnecessary_question_rate") or 0.0)
    usage_events = int(kpis.get("usage_events") or 0)
    bias_active = bool(kpis.get("clarification_bias_active"))

    target_profile = "balanced"
    target_delta = -0.1
    reason = "Stable behavior. Keep balanced defaults."
    confidence = 0.55

    if not enabled:
        target_profile = "balanced"
        target_delta = -0.1
        reason = "Adaptive policy is disabled. Enable for safer implicit autonomy."
        confidence = 0.8
    elif usage_events < 5:
        target_profile = "observe"
        target_delta = current_delta
        reason = "Not enough activity signal in the last 24h. Keep current settings."
        confidence = 0.45
    elif adaptive_forced >= 6 or bias_active:
        target_profile = "strict_safety"
        target_delta = -0.05
        reason = "Frequent adaptive ask-first forcing indicates ambiguity pressure."
        confidence = 0.8
    elif unnecessary_rate > 0.20 and adaptive_forced <= 1 and uncertain_forced <= 1:
        target_profile = "autonomy_first"
        target_delta = -0.15
        reason = "High unnecessary-question rate with low adaptive forcing suggests over-cautious behavior."
        confidence = 0.7
    elif adaptive_forced == 0 and uncertain_forced == 0 and unnecessary_rate <= 0.10:
        target_profile = "balanced"
        target_delta = -0.1
        reason = "Low friction and low ambiguity pressure."
        confidence = 0.65

    return {
        "target_profile": target_profile,
        "confidence": round(confidence, 2),
        "reason": reason,
        "current": {
            "adaptive_policy_enabled": enabled,
            "adaptive_policy_delta_threshold": current_delta,
        },
        "recommended_env": {
            "JARVIS_ADAPTIVE_POLICY_ENABLED": "true",
            "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD": str(target_delta),
        },
    }


def _maybe_emit_adaptive_policy_hud_card(session: Session, user_id: int, kpis: dict[str, Any]) -> None:
    adaptive_forced = int(kpis.get("implicit_policy_adaptive_forced_ask_24h") or 0)
    uncertain_forced = int(kpis.get("implicit_policy_uncertain_forced_ask_24h") or 0)
    bias_active = bool(kpis.get("clarification_bias_active"))
    if adaptive_forced <= 0 and uncertain_forced <= 0 and not bias_active:
        return
    dedupe_window_start = datetime.utcnow() - timedelta(hours=1)
    existing = (
        session.query(models.HudCard)
        .filter(
            models.HudCard.user_id == user_id,
            models.HudCard.card_type == "adaptive_policy_trend",
            models.HudCard.status == models.HudCardStatus.ACTIVE,
            models.HudCard.created_at >= dedupe_window_start,
        )
        .first()
    )
    if existing is not None:
        return
    payload = {
        "title": "Adaptive Policy Trend",
        "adaptive_forced_ask_24h": adaptive_forced,
        "uncertain_forced_ask_24h": uncertain_forced,
        "clarification_bias_active": bias_active,
        "adaptive_policy_enabled": bool(kpis.get("adaptive_policy_enabled")),
        "ttl_ms": 4 * 60 * 60 * 1000,
    }
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type="adaptive_policy_trend",
            payload_json=payload,
            priority=62,
            status=models.HudCardStatus.ACTIVE,
        )
    )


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
    pc_control = _pc_control_with_fallback(session, user.id)
    readiness_kpis = _readiness_kpis(session, user.id, pc_control=pc_control)
    _maybe_emit_adaptive_policy_hud_card(session, user.id, readiness_kpis)
    release_gates = _release_gates_from_kpis(readiness_kpis, pc_control)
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
        "pc_control": pc_control,
        "autonomy_operational_readiness": {
            "kpis": readiness_kpis,
            "alerts": _alerts_from_kpis(readiness_kpis, pc_control),
            "release_gates": release_gates,
            "adaptive_tuning": _adaptive_tuning_recommendation(readiness_kpis),
            "adaptive_auto_review": _adaptive_auto_review_snapshot(session, user.id),
        },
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
