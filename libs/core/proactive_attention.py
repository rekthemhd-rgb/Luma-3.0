from __future__ import annotations

import socket
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import os
from typing import Any
from urllib.parse import urlparse
from urllib.request import urlopen

from sqlalchemy.orm import Session
from sqlalchemy import text
from zoneinfo import ZoneInfo

from . import models


DEFAULT_QUIET_HOURS = {"start": "22:00", "end": "07:30", "timezone": "Europe/Berlin"}
DEFAULT_CHANNELS = {"hud": True, "mobile_push": True, "voice_hint": True}
DEFAULT_COOLDOWNS = {"calendar": 15, "email": 60, "trading": 120, "system": 10, "files": 30, "health": 30}
DEFAULT_CATEGORIES = {"calendar": True, "email": True, "trading": True, "files": True, "system": True, "health": True}
CATEGORY_MIN_PRIORITY = {"calendar": 1, "email": 0, "trading": 2, "files": 0, "system": 3, "health": 1}


@dataclass
class ActionSpecLite:
    domain: str
    action: str
    action_type: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    risk_tier: int = 0


@dataclass
class AttentionSignal:
    id: str
    category: str
    priority: int
    title: str
    message: str
    suggested_actions: list[ActionSpecLite]
    expires_at: datetime
    dedupe_key: str
    voice_hint: bool = False


@dataclass
class DeliveryDecision:
    signal: AttentionSignal
    queued_for_quiet_hours: bool
    channel: models.AttentionChannel
    delivered: bool


def ensure_policy_defaults(policy: models.NotificationPolicy) -> None:
    if policy.enabled is None:
        policy.enabled = True
    if policy.focus_mode is None:
        policy.focus_mode = False
    if policy.meeting_silence is None:
        policy.meeting_silence = True
    if policy.night_silence is None:
        policy.night_silence = True
    if policy.night_start_hour is None:
        policy.night_start_hour = 22
    if policy.night_end_hour is None:
        policy.night_end_hour = 7
    if policy.late_risk_threshold_minutes is None:
        policy.late_risk_threshold_minutes = 20
    if policy.overload_cooldown_minutes is None:
        policy.overload_cooldown_minutes = 45
    if policy.quiet_hours_json is None:
        policy.quiet_hours_json = dict(DEFAULT_QUIET_HOURS)
    else:
        merged = dict(DEFAULT_QUIET_HOURS)
        merged.update(policy.quiet_hours_json or {})
        policy.quiet_hours_json = merged
    if policy.per_channel_json is None:
        policy.per_channel_json = dict(DEFAULT_CHANNELS)
    else:
        merged = dict(DEFAULT_CHANNELS)
        merged.update(policy.per_channel_json or {})
        policy.per_channel_json = merged
    if policy.cooldowns_json is None:
        policy.cooldowns_json = dict(DEFAULT_COOLDOWNS)
    else:
        merged = dict(DEFAULT_COOLDOWNS)
        merged.update(policy.cooldowns_json or {})
        policy.cooldowns_json = merged
    if policy.categories_enabled_json is None:
        policy.categories_enabled_json = dict(DEFAULT_CATEGORIES)
    else:
        merged = dict(DEFAULT_CATEGORIES)
        merged.update(policy.categories_enabled_json or {})
        policy.categories_enabled_json = merged
    if policy.max_notifications_per_hour is None or policy.max_notifications_per_hour <= 0:
        policy.max_notifications_per_hour = 4
    if policy.max_notifications_per_day is None or policy.max_notifications_per_day <= 0:
        policy.max_notifications_per_day = 20
    policy.minimum_priority_to_notify = max(0, min(3, int(policy.minimum_priority_to_notify or 0)))


def collect_signals(session: Session, user: models.User, now: datetime | None = None) -> list[AttentionSignal]:
    now = now or datetime.utcnow()
    signals: list[AttentionSignal] = []
    signals.extend(_calendar_collector(session, user, now))
    signals.extend(_email_collector(session, user, now))
    signals.extend(_task_collector(session, user, now))
    signals.extend(_world_risk_collector(session, user, now))
    signals.extend(_trading_collector(session, user, now))
    signals.extend(_system_collector(session, now))
    return signals


def apply_decision_engine(
    session: Session,
    user: models.User,
    policy: models.NotificationPolicy,
    signals: list[AttentionSignal],
    now: datetime | None = None,
) -> list[DeliveryDecision]:
    now = now or datetime.utcnow()
    ensure_policy_defaults(policy)
    if not policy.enabled:
        return []

    history = _recent_attention_history(session, user.id, now - timedelta(days=2))
    hour_count = _delivered_count(history, now - timedelta(hours=1))
    day_count = _delivered_count(history, now - timedelta(days=1))
    in_quiet = _in_quiet_hours(policy, now)
    categories_enabled = policy.categories_enabled_json or {}
    cooldowns = policy.cooldowns_json or {}

    ranked = sorted(signals, key=lambda item: (item.priority, item.expires_at), reverse=True)
    decisions: list[DeliveryDecision] = []

    for signal in ranked:
        if len(decisions) >= 2:
            break
        if not categories_enabled.get(signal.category, True):
            continue
        required_priority = max(
            int(policy.minimum_priority_to_notify or 0),
            int(CATEGORY_MIN_PRIORITY.get(signal.category, 0)),
        )
        if signal.priority < required_priority:
            continue
        cooldown_minutes = int(cooldowns.get(signal.category, DEFAULT_COOLDOWNS.get(signal.category, 30)))
        if _dedupe_hit(history, signal.dedupe_key, now, cooldown_minutes):
            continue
        queued_for_quiet = in_quiet and signal.priority < 3
        should_deliver = not queued_for_quiet
        if should_deliver:
            if hour_count >= int(policy.max_notifications_per_hour):
                continue
            if day_count >= int(policy.max_notifications_per_day):
                continue
        channel = _select_channel(policy, signal)
        decisions.append(
            DeliveryDecision(
                signal=signal,
                queued_for_quiet_hours=queued_for_quiet,
                channel=channel,
                delivered=should_deliver,
            )
        )
        if should_deliver:
            hour_count += 1
            day_count += 1
    return decisions


def save_decision(
    session: Session,
    user_id: int,
    decision: DeliveryDecision,
    snapshot_id: int | None = None,
    now: datetime | None = None,
) -> models.AttentionDecision:
    now = now or datetime.utcnow()
    signal = decision.signal
    payload = {
        "attention_signal": True,
        "signal_id": signal.id,
        "category": signal.category,
        "priority": signal.priority,
        "title": signal.title,
        "message": signal.message,
        "suggested_actions": [
            {
                "domain": action.domain,
                "action": action.action,
                "action_type": action.action_type,
                "args": action.args,
                "risk_tier": action.risk_tier,
                "requires_approval": action.risk_tier >= 2,
                "why_now": _why_now(signal, action),
            }
            for action in signal.suggested_actions
        ],
        "dedupe_key": signal.dedupe_key,
        "expires_at": signal.expires_at.isoformat(),
        "voice_hint": bool(signal.voice_hint),
        "queued_for_quiet_hours": decision.queued_for_quiet_hours,
        "delivered_at": now.isoformat() if decision.delivered else None,
    }
    record = models.AttentionDecision(
        user_id=user_id,
        snapshot_id=snapshot_id,
        decision_type=models.AttentionDecisionType.NOTIFY,
        channel=decision.channel,
        message=signal.message,
        reason=f"attention:{signal.category}",
        urgency_score=_urgency_from_priority(signal.priority),
        payload_json=payload,
        requires_ack=signal.priority >= 2,
        status=models.AttentionDecisionStatus.PENDING,
        created_at=now,
    )
    session.add(record)
    session.flush()
    return record


def _calendar_collector(session: Session, user: models.User, now: datetime) -> list[AttentionSignal]:
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    events = (snapshot.next_events_json or []) if snapshot else []
    if not events:
        return []
    window_minutes = int(os.getenv("ATTENTION_CALENDAR_WINDOW_MINUTES", "45"))
    mobility = (
        session.query(models.MobilityProfile)
        .filter(models.MobilityProfile.user_id == user.id)
        .first()
    )
    buffer_minutes = mobility.buffer_minutes if mobility else 10
    signals: list[AttentionSignal] = []
    for event in events:
        event_id = str(event.get("id") or event.get("event_id") or "")
        start = _parse_datetime(event.get("start"))
        if not event_id or not start:
            continue
        delta = int((start - now.replace(tzinfo=timezone.utc)).total_seconds() / 60)
        if delta < 0 or delta > window_minutes:
            continue
        title = str(event.get("title") or event.get("summary") or "Upcoming event")
        if mobility:
            leave_at = (start - timedelta(minutes=buffer_minutes)).astimezone(timezone.utc).strftime("%H:%M")
            message = f"{title} startet bald. Spaetestens um {leave_at} losgehen."
        else:
            message = f"Erinnerung: {title} startet in {delta} Minuten."
        dedupe_key = f"calendar:{event_id}:{window_minutes}"
        signals.append(
            AttentionSignal(
                id=f"calendar-{event_id}-{int(now.timestamp())}",
                category="calendar",
                priority=1,
                title="Kalender Erinnerung",
                message=message,
                suggested_actions=[
                    ActionSpecLite(
                        domain="calendar",
                        action="open_event",
                        action_type="open_calendar_event",
                        args={"event_id": event_id},
                        risk_tier=0,
                    )
                ],
                expires_at=now + timedelta(minutes=max(5, delta + 5)),
                dedupe_key=dedupe_key,
                voice_hint=True,
            )
        )
    return signals


def _email_collector(session: Session, user: models.User, now: datetime) -> list[AttentionSignal]:
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    comms = (snapshot.comms_summary_json or {}) if snapshot else {}
    important_unread = int(comms.get("unread_important_emails") or 0)
    unread_total = int(comms.get("unread_total") or 0)
    draft_count = (
        session.query(models.EmailDraft)
        .filter(models.EmailDraft.user_id == user.id, models.EmailDraft.status == "draft")
        .count()
    )
    important_threshold = int(os.getenv("ATTENTION_EMAIL_IMPORTANT_THRESHOLD", "3"))
    drafts_threshold = int(os.getenv("ATTENTION_EMAIL_DRAFT_THRESHOLD", "2"))
    if important_unread < important_threshold and draft_count < drafts_threshold:
        return []
    title = "E-Mail Batch Hinweis"
    message = (
        f"{important_unread} wichtige ungelesene Mails und {draft_count} offene Entwuerfe. "
        f"Insgesamt {unread_total} ungelesen."
    )
    return [
        AttentionSignal(
            id=f"email-batch-{int(now.timestamp())}",
            category="email",
            priority=1 if important_unread < 6 else 2,
            title=title,
            message=message,
            suggested_actions=[
                ActionSpecLite(
                    domain="email",
                    action="review_batch",
                    action_type="review_email_batch",
                    args={"focus": "important"},
                    risk_tier=0,
                )
            ],
            expires_at=now + timedelta(hours=2),
            dedupe_key=f"email:batch:{now.date().isoformat()}",
        )
    ]


def _trading_collector(session: Session, user: models.User, now: datetime) -> list[AttentionSignal]:
    config = (
        session.query(models.TradeConfig)
        .filter(models.TradeConfig.user_id == user.id)
        .first()
    )
    if not config:
        return []
    day_start = datetime(now.year, now.month, now.day)
    joined = (
        session.query(models.TradeExecution, models.TradeProposal)
        .join(models.TradeProposal, models.TradeProposal.id == models.TradeExecution.proposal_id)
        .filter(
            models.TradeProposal.user_id == user.id,
            models.TradeExecution.created_at >= day_start,
            models.TradeExecution.paper.is_(True),
        )
        .all()
    )
    if not joined:
        return []
    pnl_values = [float(execution.realized_pnl or 0.0) for execution, _ in joined]
    daily_pnl = float(sum(pnl_values))
    max_daily_loss = float(abs(config.max_daily_loss or 0.0))
    drawdown_spike = False
    if len(pnl_values) >= 5:
        latest_window = pnl_values[-5:]
        drawdown_spike = sum(latest_window) <= -(0.4 * max_daily_loss) if max_daily_loss > 0 else sum(latest_window) < 0
    loss_triggered = max_daily_loss > 0 and daily_pnl <= -max_daily_loss
    if not loss_triggered and not drawdown_spike:
        return []
    reason = "daily_loss" if loss_triggered else "drawdown_spike"
    message = (
        f"Trading Risiko erkannt ({reason}). Tages-PnL: {daily_pnl:.2f}. "
        "Vorschlag: Strategie-Review starten."
    )
    return [
        AttentionSignal(
            id=f"trading-risk-{int(now.timestamp())}",
            category="trading",
            priority=2,
            title="Trading Risiko",
            message=message,
            suggested_actions=[
                ActionSpecLite(
                    domain="trading",
                    action="review_risk",
                    action_type="review_trading_risk",
                    args={"reason": reason},
                    risk_tier=0,
                )
            ],
            expires_at=now + timedelta(hours=4),
            dedupe_key=f"trading:risk:{now.date().isoformat()}",
        )
    ]


def _task_collector(session: Session, user: models.User, now: datetime) -> list[AttentionSignal]:
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    tasks = (snapshot.active_tasks_json or []) if snapshot else []
    if not tasks:
        return []
    due_soon_window = int(os.getenv("ATTENTION_TASK_DUE_SOON_MINUTES", "20"))
    overdue: list[dict] = []
    due_soon: list[dict] = []
    for task in tasks:
        if not isinstance(task, dict):
            continue
        task_id = str(task.get("id") or task.get("task_id") or "")
        if not task_id:
            continue
        status = str(task.get("status") or "pending").strip().lower()
        if status in {"done", "completed", "success"}:
            continue
        due_at = _parse_datetime(task.get("due_at"))
        if not due_at:
            continue
        delta = int((due_at - now.replace(tzinfo=timezone.utc)).total_seconds() / 60)
        if delta < 0:
            overdue.append(task)
        elif delta <= due_soon_window:
            due_soon.append(task)
    if not overdue and not due_soon:
        return []
    if overdue:
        top = overdue[0]
        task_id = str(top.get("id") or top.get("task_id"))
        title = str(top.get("title") or top.get("name") or "Task")
        return [
            AttentionSignal(
                id=f"task-overdue-{task_id}-{int(now.timestamp())}",
                category="health",
                priority=2,
                title="Task ueberfaellig",
                message=f"'{title}' ist ueberfaellig. Empfehlung: direkt priorisieren.",
                suggested_actions=[
                    ActionSpecLite(
                        domain="tasks",
                        action="review_overdue",
                        action_type="review_task_queue",
                        args={"task_id": task_id},
                        risk_tier=0,
                    )
                ],
                expires_at=now + timedelta(hours=2),
                dedupe_key=f"tasks:overdue:{task_id}:{now.date().isoformat()}",
            )
        ]
    top = due_soon[0]
    task_id = str(top.get("id") or top.get("task_id"))
    title = str(top.get("title") or top.get("name") or "Task")
    return [
        AttentionSignal(
            id=f"task-soon-{task_id}-{int(now.timestamp())}",
            category="health",
            priority=1,
            title="Task faellig",
            message=f"'{title}' wird bald faellig.",
            suggested_actions=[
                ActionSpecLite(
                    domain="tasks",
                    action="review_due_soon",
                    action_type="review_task_queue",
                    args={"task_id": task_id},
                    risk_tier=0,
                )
            ],
            expires_at=now + timedelta(hours=1),
            dedupe_key=f"tasks:due_soon:{task_id}:{now.date().isoformat()}",
        )
    ]


def _world_risk_collector(session: Session, user: models.User, now: datetime) -> list[AttentionSignal]:
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    risks = (snapshot.derived_risks_json or []) if snapshot else []
    if not risks:
        return []
    normalized = [str(item).strip().lower() for item in risks if str(item).strip()]
    if not normalized:
        return []
    severe_tokens = {"home_security", "emergency", "critical_alert", "incident"}
    severe = [risk for risk in normalized if risk in severe_tokens]
    top_risk = severe[0] if severe else normalized[0]
    priority = 3 if severe else 2
    return [
        AttentionSignal(
            id=f"risk-{top_risk}-{int(now.timestamp())}",
            category="health",
            priority=priority,
            title="Weltzustand Risiko",
            message=f"Aktives Risiko erkannt: {top_risk}.",
            suggested_actions=[
                ActionSpecLite(
                    domain="world",
                    action="open_risk_brief",
                    action_type="review_world_risk",
                    args={"risk": top_risk},
                    risk_tier=1 if severe else 0,
                )
            ],
            expires_at=now + timedelta(minutes=45),
            dedupe_key=f"world:risk:{top_risk}:{now.date().isoformat()}",
            voice_hint=priority >= 3,
        )
    ]


def _system_collector(session: Session, now: datetime) -> list[AttentionSignal]:
    checks: list[tuple[str, bool, str]] = []
    db_ok = True
    try:
        session.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    checks.append(("db", db_ok, "Database check failed"))
    checks.append(("redis", _redis_ping(), "Redis not reachable"))
    checks.append(("worker", True, "Worker heartbeat missing"))
    checks.append(("voice", _http_health(os.getenv("VOICE_HEALTH_URL", "http://voice:7000/healthz")), "Voice health check failed"))
    checks.append(("vision", _http_health(os.getenv("VISION_HEALTH_URL", "http://vision:8000/healthz")), "Vision health check failed"))
    checks.append(("api", _http_health(os.getenv("API_HEALTH_URL", "http://api:8000/healthz")), "API health check failed"))

    signals: list[AttentionSignal] = []
    for service, ok, message in checks:
        if ok:
            continue
        signals.append(
            AttentionSignal(
                id=f"system-{service}-{int(now.timestamp())}",
                category="system",
                priority=3,
                title=f"System Alert: {service}",
                message=message,
                suggested_actions=[
                    ActionSpecLite(
                        domain="system",
                        action="diagnostics",
                        action_type="check_system_health",
                        args={"service": service},
                        risk_tier=0,
                    )
                ],
                expires_at=now + timedelta(minutes=30),
                dedupe_key=f"system:health:{service}",
            )
        )
    return signals


def _recent_attention_history(session: Session, user_id: int, since: datetime) -> list[models.AttentionDecision]:
    return (
        session.query(models.AttentionDecision)
        .filter(models.AttentionDecision.user_id == user_id, models.AttentionDecision.created_at >= since)
        .order_by(models.AttentionDecision.created_at.desc())
        .all()
    )


def _delivered_count(history: list[models.AttentionDecision], since: datetime) -> int:
    count = 0
    for item in history:
        payload = item.payload_json or {}
        if not payload.get("attention_signal"):
            continue
        delivered_at = payload.get("delivered_at")
        if not delivered_at:
            continue
        delivered_ts = _parse_datetime(delivered_at)
        if delivered_ts and delivered_ts >= since.replace(tzinfo=timezone.utc):
            count += 1
    return count


def _dedupe_hit(history: list[models.AttentionDecision], dedupe_key: str, now: datetime, cooldown_minutes: int) -> bool:
    min_ts = now.replace(tzinfo=timezone.utc) - timedelta(minutes=max(1, cooldown_minutes))
    for item in history:
        payload = item.payload_json or {}
        if payload.get("dedupe_key") != dedupe_key:
            continue
        ts = _parse_datetime(payload.get("delivered_at")) or item.created_at.replace(tzinfo=timezone.utc)
        if ts >= min_ts:
            return True
    return False


def _select_channel(policy: models.NotificationPolicy, signal: AttentionSignal) -> models.AttentionChannel:
    channels = policy.per_channel_json or {}
    if channels.get("hud", True):
        return models.AttentionChannel.HUD
    if channels.get("mobile_push", True):
        return models.AttentionChannel.PHONE_PUSH
    if channels.get("voice_hint", True):
        return models.AttentionChannel.VOICE
    return models.AttentionChannel.HUD


def _in_quiet_hours(policy: models.NotificationPolicy, now: datetime) -> bool:
    quiet = policy.quiet_hours_json or DEFAULT_QUIET_HOURS
    timezone_name = str(quiet.get("timezone") or "Europe/Berlin")
    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = ZoneInfo("UTC")
    local_now = now.replace(tzinfo=timezone.utc).astimezone(tz)
    start_hour, start_minute = _parse_hhmm(str(quiet.get("start") or "22:00"))
    end_hour, end_minute = _parse_hhmm(str(quiet.get("end") or "07:30"))
    start = local_now.replace(hour=start_hour, minute=start_minute, second=0, microsecond=0)
    end = local_now.replace(hour=end_hour, minute=end_minute, second=0, microsecond=0)
    if start <= end:
        return start <= local_now <= end
    return local_now >= start or local_now <= end


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hour_str, minute_str = value.split(":", 1)
        hour = max(0, min(23, int(hour_str)))
        minute = max(0, min(59, int(minute_str)))
        return hour, minute
    except Exception:
        return 22, 0


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    except ValueError:
        return None


def _urgency_from_priority(priority: int) -> int:
    p = max(0, min(3, int(priority)))
    return [20, 45, 70, 95][p]


def _why_now(signal: AttentionSignal, action: ActionSpecLite) -> str:
    if signal.category == "calendar":
        return "Das Event liegt im nahen Zeitfenster und braucht jetzt Aufmerksamkeit."
    if signal.category == "email":
        return "Wichtige ungelesene Mails und offene Entwuerfe haben die Batch-Schwelle erreicht."
    if signal.category == "trading":
        return "Risikomuster im aktuellen Tagesverlauf deuten auf Handlungsbedarf hin."
    if signal.category == "system":
        return "Mindestens ein System-Healthcheck ist fehlgeschlagen."
    if signal.category == "health":
        return "Ein aktives Risiko im Weltzustand wurde erkannt und priorisiert."
    return f"Aktuelle Prioritaet {signal.priority} fuer {action.domain}.{action.action}."


def _redis_ping() -> bool:
    broker = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
    parsed = urlparse(broker)
    host = parsed.hostname or "redis"
    port = int(parsed.port or 6379)
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True
    except OSError:
        return False


def _http_health(url: str) -> bool:
    try:
        with urlopen(url, timeout=2.0) as response:  # noqa: S310
            return 200 <= int(response.status) < 300
    except Exception:
        return False
