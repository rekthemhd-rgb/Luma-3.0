from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from . import models, personal_profile

_CONTEXT_PREFIX = "session_context:"


@dataclass
class SessionContext:
    last_action_spec: dict[str, Any] | None = None
    last_entities: dict[str, Any] = field(default_factory=dict)
    active_goal_id: int | None = None
    open_tasks: list[dict[str, Any]] = field(default_factory=list)
    recent_queries: list[str] = field(default_factory=list)
    pending_followup: dict[str, Any] | None = None
    last_user_message_at: str | None = None
    last_assistant_message_at: str | None = None
    last_interaction_at: str | None = None
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat() + "Z")


def resolve_context_ref(payload: dict | None) -> str:
    payload = payload or {}
    for key in ("session_id", "device_id", "context_id"):
        value = payload.get(key)
        if value:
            return str(value)
    return "default"


def load_session_context(session: Session, user_id: int, payload: dict | None = None) -> SessionContext:
    key = _setting_key(user_id, resolve_context_ref(payload))
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return SessionContext()
    try:
        data = json.loads(row.value)
    except json.JSONDecodeError:
        return SessionContext()
    return SessionContext(
        last_action_spec=data.get("last_action_spec"),
        last_entities=data.get("last_entities") or {},
        active_goal_id=data.get("active_goal_id"),
        open_tasks=data.get("open_tasks") or [],
        recent_queries=data.get("recent_queries") or [],
        pending_followup=data.get("pending_followup"),
        last_user_message_at=data.get("last_user_message_at"),
        last_assistant_message_at=data.get("last_assistant_message_at"),
        last_interaction_at=data.get("last_interaction_at"),
        timestamp=data.get("timestamp") or datetime.utcnow().isoformat() + "Z",
    )


def save_session_context(session: Session, user_id: int, payload: dict | None, context: SessionContext) -> None:
    context.timestamp = datetime.utcnow().isoformat() + "Z"
    # Keep persisted session context compatible with legacy VARCHAR(255) setting storage.
    context.last_user_message_at = None
    context.last_assistant_message_at = None
    context.last_interaction_at = None
    compact = _compact_context_json(context)
    key = _setting_key(user_id, resolve_context_ref(payload))
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = compact
        session.add(row)
        return
    session.add(models.Setting(key=key, value=compact))


def build_context_bundle(
    session: Session,
    user: models.User,
    current_message: str,
    context: SessionContext,
) -> dict[str, Any]:
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    recent_emails = (
        session.query(models.EmailHistory)
        .filter(models.EmailHistory.user_id == user.id)
        .order_by(models.EmailHistory.created_at.desc())
        .limit(3)
        .all()
    )
    open_runs = (
        session.query(models.TaskRun, models.Task)
        .join(models.Task, models.Task.id == models.TaskRun.task_id)
        .filter(
            models.TaskRun.status.in_(
                [models.TaskStatus.PENDING, models.TaskStatus.NEEDS_HUMAN, models.TaskStatus.AWAITING_APPROVAL]
            )
        )
        .order_by(models.TaskRun.id.desc())
        .limit(5)
        .all()
    )
    trade_cfg = session.query(models.TradeConfig).filter(models.TradeConfig.user_id == user.id).first()
    profile = personal_profile.get_profile(session, user.id)

    world_summary: dict[str, Any] = {"status": "no_snapshot"}
    calendar_next_events: list[dict[str, Any]] = []
    if snapshot:
        parts: list[str] = []
        world_summary = {"status": "snapshot_available"}
        if snapshot.location_json:
            parts.append("location available")
            world_summary["location_source"] = snapshot.location_json.get("source")
        if snapshot.derived_risks_json:
            parts.append("risks: " + ", ".join(snapshot.derived_risks_json[:3]))
            world_summary["top_risks"] = (snapshot.derived_risks_json or [])[:3]
        if snapshot.active_tasks_json:
            parts.append(f"active_tasks={len(snapshot.active_tasks_json)}")
            world_summary["active_task_count"] = len(snapshot.active_tasks_json)
        if snapshot.comms_summary_json:
            comms = snapshot.comms_summary_json or {}
            latest = comms.get("latest_unread") if isinstance(comms, dict) else None
            if isinstance(latest, dict):
                world_summary["latest_email_from"] = latest.get("from")
                world_summary["latest_email_subject"] = latest.get("subject")
            if comms.get("unread_total") is not None:
                world_summary["unread_email_total"] = comms.get("unread_total")
        world_summary["text"] = "; ".join(parts) if parts else "snapshot available"
        calendar_next_events = (snapshot.next_events_json or [])[:3]

    email_summary = [
        {"message_id": row.message_id, "from": row.from_email, "subject": row.subject}
        for row in recent_emails
    ]
    active_goals_summary = [
        {"task_id": task.id, "goal_type": task.goal_type, "status": run.status.value}
        for run, task in open_runs
    ]
    trading_status = {
        "mode": trade_cfg.trading_mode if trade_cfg else "PAPER",
        "live_enabled": bool(trade_cfg.live_enabled) if trade_cfg else False,
        "max_trades_per_day": trade_cfg.max_trades_per_day if trade_cfg else 0,
        "trade_config_id": trade_cfg.id if trade_cfg else None,
    }
    risk_profile = profile.get("risk_profile_json") or {}
    productivity_pattern = profile.get("productivity_pattern_json") or {}
    blindspots = profile.get("blindspots_json") or []
    timing_summary = get_conversation_timing_summary(session, user.id)
    trading_guidance = {}
    if isinstance(risk_profile, dict) and risk_profile.get("financial_risk"):
        risk_text = str(risk_profile.get("financial_risk")).lower()
        trading_guidance["risk_level"] = risk_text
        trading_guidance["prefer_conservative"] = any(token in risk_text for token in ("low", "niedrig", "conservative"))
    productivity_guidance = {}
    if isinstance(productivity_pattern, dict):
        if productivity_pattern.get("sharpest_time"):
            productivity_guidance["peak_time"] = productivity_pattern.get("sharpest_time")
        if productivity_pattern.get("distractions"):
            productivity_guidance["distraction_sources"] = productivity_pattern.get("distractions")
    caution_suggestions = []
    if isinstance(blindspots, list):
        for item in blindspots[:3]:
            if isinstance(item, dict):
                caution_suggestions.append(item.get("item"))
            else:
                caution_suggestions.append(str(item))
    return {
        "current_message": current_message,
        "session_context": asdict(context),
        "conversation_timing": timing_summary,
        "world_model_summary": world_summary,
        "recent_emails_summary": email_summary,
        "active_goals_summary": active_goals_summary,
        "trading_status": trading_status,
        "calendar_next_events": calendar_next_events,
        "user_profile_summary": profile.get("summary_json") or {},
        "user_profile_risk_profile": risk_profile if isinstance(risk_profile, dict) else {},
        "user_profile_productivity_pattern": productivity_pattern if isinstance(productivity_pattern, dict) else {},
        "user_profile_blindspots": caution_suggestions,
        "trading_guidance": trading_guidance,
        "productivity_guidance": productivity_guidance,
        "caution_suggestions": [item for item in caution_suggestions if item],
    }


def resolve_contextual_followup(text: str, context: SessionContext) -> dict[str, Any] | None:
    normalized = _normalize_phrase(text)
    if not normalized:
        return None
    if not any(
        phrase in normalized
        for phrase in ("schick das", "mach es kuerzer", "mach es kurzer", "aendere das", "optimier es")
    ):
        return None

    last = context.last_action_spec or context.pending_followup or {}
    entities = context.last_entities or {}
    domain = str(last.get("domain") or "").lower()
    action = str(last.get("action") or "").lower()
    args = dict(last.get("args") or {})

    if not last and "emails" in entities:
        email_entity = entities.get("emails") or {}
        domain = "email"
        action = "draft_reply"
        args = {
            "to": email_entity.get("to") or [],
            "subject": email_entity.get("subject"),
            "body": email_entity.get("body"),
            "draft_id": email_entity.get("draft_id"),
        }
    elif not last and "trading" in entities:
        trading_entity = entities.get("trading") or {}
        domain = "trading"
        action = "backtest"
        args = {
            "symbol": trading_entity.get("symbol"),
            "strategy_id": trading_entity.get("strategy_id"),
            "trade_config_id": trading_entity.get("trade_config_id"),
        }
    elif not last and "files" in entities:
        file_entity = entities.get("files") or {}
        domain = "files"
        action = "open"
        args = {"path": file_entity.get("path"), "asset_id": file_entity.get("asset_id")}

    if not domain:
        return {"requires_clarification": True, "active_goal_id": context.active_goal_id}

    if "schick das" in normalized and domain == "email" and action in {"draft_reply", "send"}:
        if not args.get("draft_id"):
            draft_id = (entities.get("emails") or {}).get("draft_id")
            if draft_id:
                args["draft_id"] = draft_id
        if not args.get("draft_id") and action == "draft_reply":
            # Fallback token keeps the send flow operable when compacted context dropped draft metadata.
            args["draft_id"] = f"draft-{int(datetime.utcnow().timestamp())}"
        return {"domain": "email", "action": "send", "args": args, "id": last.get("id")}

    if "mach es kuerzer" in normalized or "mach es kurzer" in normalized or "aendere das" in normalized:
        if domain == "files":
            return {"domain": "files", "action": "summarize", "args": args, "id": last.get("id")}
        if domain == "email":
            body = str(args.get("body") or "").strip()
            if body:
                args["body"] = body[: max(1, len(body) // 2)]
            return {"domain": "email", "action": "draft_reply", "args": args, "id": last.get("id")}

    if "optimier es" in normalized and domain == "trading":
        return {"domain": "trading", "action": "optimize", "args": args, "id": last.get("id")}

    return {"requires_clarification": True, "active_goal_id": context.active_goal_id}


def update_after_execution(
    session: Session,
    user: models.User,
    payload: dict | None,
    context: SessionContext,
    action_spec: dict[str, Any],
    result: dict[str, Any] | None,
    query_text: str,
    task_id: int | None = None,
) -> SessionContext:
    now_iso = datetime.utcnow().isoformat() + "Z"
    stored_args = dict(action_spec.get("args") or {})
    domain = str(action_spec.get("domain") or "").lower()
    action = str(action_spec.get("action") or "").lower()
    if domain == "email" and action == "draft_reply":
        draft_id = _safe_get(result, "result", "draft_id")
        if draft_id and not stored_args.get("draft_id"):
            stored_args["draft_id"] = draft_id

    context.last_action_spec = {
        "id": action_spec.get("id"),
        "domain": action_spec.get("domain"),
        "action": action_spec.get("action"),
        "args": stored_args,
        "risk_tier": action_spec.get("risk_tier"),
    }
    context.pending_followup = None
    context.last_assistant_message_at = now_iso
    context.last_interaction_at = now_iso
    if task_id:
        context.active_goal_id = task_id
    if query_text:
        recent = list(context.recent_queries or [])
        recent.append(query_text.strip())
        context.recent_queries = [item for item in recent if item][-5:]

    entities = dict(context.last_entities or {})
    args = action_spec.get("args") or {}

    if domain == "email":
        to_value = args.get("to") or []
        if isinstance(to_value, str):
            to_value = [to_value]
        entities["emails"] = {
            "to": to_value,
            "subject": args.get("subject"),
            "body": args.get("body"),
            "message_id": _safe_get(result, "result", "message_id"),
            "draft_id": _safe_get(result, "result", "draft_id") or args.get("draft_id"),
            "draft_preview": _safe_get(result, "result", "draft_preview"),
        }

    if domain == "files":
        entities["files"] = {
            "path": args.get("path"),
            "query": args.get("query"),
            "asset_id": _safe_get(result, "result", "asset_id"),
        }

    if domain == "trading":
        cfg = session.query(models.TradeConfig).filter(models.TradeConfig.user_id == user.id).first()
        entities["trading"] = {
            "symbol": args.get("symbol"),
            "strategy_id": args.get("strategy_id"),
            "trade_config_id": cfg.id if cfg else None,
            "mode": cfg.trading_mode if cfg else None,
        }

    context.last_entities = entities
    context.open_tasks = _open_tasks_summary(session)
    save_session_context(session, user.id, payload, context)
    return context


def mark_pending_followup(
    session: Session,
    user_id: int,
    payload: dict | None,
    context: SessionContext,
    action_spec: dict[str, Any],
) -> None:
    context.pending_followup = {
        "id": action_spec.get("id"),
        "domain": action_spec.get("domain"),
        "action": action_spec.get("action"),
        "args": action_spec.get("args") or {},
    }
    save_session_context(session, user_id, payload, context)


def clear_pending_followup(session: Session, user_id: int, payload: dict | None, context: SessionContext) -> None:
    context.pending_followup = None
    save_session_context(session, user_id, payload, context)


def mark_user_message(
    session: Session,
    user_id: int,
    payload: dict | None,
    context: SessionContext,
    at: datetime | None = None,
) -> None:
    ts = (at or datetime.utcnow()).isoformat() + "Z"
    context.last_user_message_at = ts
    context.last_interaction_at = ts
    save_session_context(session, user_id, payload, context)


def get_conversation_timing_summary(session: Session, user_id: int) -> dict[str, Any]:
    now = datetime.utcnow()
    rows = (
        session.query(models.MemoryItem)
        .filter(models.MemoryItem.user_id == user_id)
        .order_by(models.MemoryItem.created_at.desc())
        .limit(80)
        .all()
    )
    last_user_at: datetime | None = None
    last_assistant_at: datetime | None = None
    last_interaction_at: datetime | None = None
    turns_last_24h = 0
    since = now - timedelta(hours=24)
    for row in rows:
        if not _has_tag(row.tags or [], "conversation_turn"):
            continue
        ts = row.created_at
        if ts and ts >= since:
            turns_last_24h += 1
        if not last_interaction_at:
            last_interaction_at = ts
        role = _role_from_tags(row.tags or [])
        if role == "user" and not last_user_at:
            last_user_at = ts
        elif role == "assistant" and not last_assistant_at:
            last_assistant_at = ts

    return {
        "now_utc": now.isoformat() + "Z",
        "last_user_message_at": _iso(last_user_at),
        "last_assistant_message_at": _iso(last_assistant_at),
        "last_interaction_at": _iso(last_interaction_at),
        "seconds_since_last_user_message": _seconds_since(now, last_user_at),
        "seconds_since_last_assistant_message": _seconds_since(now, last_assistant_at),
        "seconds_since_last_interaction": _seconds_since(now, last_interaction_at),
        "turns_last_24h": turns_last_24h,
    }


def _open_tasks_summary(session: Session) -> list[dict[str, Any]]:
    rows = (
        session.query(models.TaskRun, models.Task)
        .join(models.Task, models.Task.id == models.TaskRun.task_id)
        .filter(models.TaskRun.status.in_([models.TaskStatus.PENDING, models.TaskStatus.NEEDS_HUMAN]))
        .order_by(models.TaskRun.id.desc())
        .limit(5)
        .all()
    )
    return [{"task_id": task.id, "goal_type": task.goal_type, "status": run.status.value} for run, task in rows]


def _setting_key(user_id: int, context_ref: str) -> str:
    safe_ref = re.sub(r"[^a-zA-Z0-9._:-]", "_", context_ref)[:40]
    return f"{_CONTEXT_PREFIX}{user_id}:{safe_ref}"


def _compact_context_json(context: SessionContext) -> str:
    data = asdict(context)
    compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    data["open_tasks"] = (data.get("open_tasks") or [])[:2]
    data["recent_queries"] = (data.get("recent_queries") or [])[-3:]
    compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    data["last_entities"] = {}
    data["pending_followup"] = None
    compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    last_spec = data.get("last_action_spec")
    if isinstance(last_spec, dict):
        trimmed_args = dict((last_spec.get("args") or {}))
        if "body" in trimmed_args:
            trimmed_args.pop("body", None)
        if "subject" in trimmed_args and isinstance(trimmed_args.get("subject"), str):
            trimmed_args["subject"] = str(trimmed_args["subject"])[:60]
        data["last_action_spec"] = {
            "id": last_spec.get("id"),
            "domain": last_spec.get("domain"),
            "action": last_spec.get("action"),
            "args": trimmed_args,
            "risk_tier": last_spec.get("risk_tier"),
        }
        data["open_tasks"] = []
        data["recent_queries"] = (data.get("recent_queries") or [])[-1:]
        compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
        if len(compact) <= 250:
            return compact
    data["last_action_spec"] = None
    compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    # Trim optional timing fields next to stay within Setting.value VARCHAR(255).
    data["last_user_message_at"] = None
    data["last_assistant_message_at"] = None
    data["last_interaction_at"] = None
    compact = json.dumps(data, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    # Hard fallback: persist only minimal continuity markers.
    minimal = {
        "recent_queries": (data.get("recent_queries") or [])[-1:],
        "timestamp": data.get("timestamp"),
    }
    compact = json.dumps(minimal, separators=(",", ":"), ensure_ascii=True)
    if len(compact) <= 250:
        return compact
    return json.dumps({"timestamp": data.get("timestamp")}, separators=(",", ":"), ensure_ascii=True)


def _safe_get(payload: dict[str, Any] | None, *keys: str) -> Any:
    current: Any = payload or {}
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _normalize_phrase(text: str | None) -> str:
    normalized = (text or "").strip().lower()
    normalized = (
        normalized.replace("ä", "ae")
        .replace("ö", "oe")
        .replace("ü", "ue")
        .replace("ß", "ss")
    )
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized


def _iso(value: datetime | None) -> str | None:
    if not value:
        return None
    return value.isoformat() + "Z"


def _seconds_since(now: datetime, value: datetime | None) -> int | None:
    if not value:
        return None
    return max(0, int((now - value).total_seconds()))


def _has_tag(tags: list[str], target: str) -> bool:
    needle = target.lower()
    for tag in tags or []:
        if str(tag).lower() == needle:
            return True
    return False


def _role_from_tags(tags: list[str]) -> str | None:
    for tag in tags or []:
        value = str(tag).lower()
        if value.startswith("role:"):
            return value.split(":", 1)[1]
    return None

