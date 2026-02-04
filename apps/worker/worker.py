from __future__ import annotations

import os
from celery import Celery

from datetime import datetime, timedelta

import json
from pathlib import Path

from libs.core import approvals, backup_orchestrator, coaching, firetv, home_assistant, knowledge_vault, models, privacy, proactive, user_model, vault
from libs.core.calendar_tools import CalendarEvent
from libs.core.crypto import decrypt
from libs.core.google_calendar_client import GoogleCalendarClient
from libs.core.maps import get_maps_provider
from libs.core.executor import execute_plan, _cleanup_expired_memory
from libs.core.attention_engine import AttentionEngine
from libs.core.world import WorldStateAggregator
from libs.core.database import get_session

from apps.api.app.event_bus import event_bus

BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
BACKEND_URL = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/0")

celery_app = Celery("atlas-worker", broker=BROKER_URL, backend=BACKEND_URL)
celery_app.conf.timezone = "UTC"
celery_app.conf.beat_schedule = {
    "proactive_planning": {
        "task": "worker.proactive_planning",
        "schedule": 300.0,
    },
    "vault_ingest": {
        "task": "worker.vault_ingest",
        "schedule": 120.0,
    },
    "world_state_snapshot": {
        "task": "worker.world_state_snapshot",
        "schedule": float(os.getenv("WORLD_STATE_INTERVAL", "300")),
    },
    "attention_engine_tick": {
        "task": "worker.attention_engine_tick",
        "schedule": float(os.getenv("ATTENTION_ENGINE_INTERVAL", "180")),
    },
    "user_model_weekly_report": {
        "task": "worker.user_model_weekly_report",
        "schedule": float(os.getenv("USER_MODEL_WEEKLY_INTERVAL", "604800")),
    },
    "privacy_purge": {
        "task": "worker.privacy_purge",
        "schedule": float(os.getenv("PRIVACY_PURGE_INTERVAL", "86400")),
    },
}


@celery_app.task(name="worker.execute_plan")
def execute_plan_task(task_id: int) -> str:
    return execute_plan(task_id)


@celery_app.task(name="worker.prune_memory")
def prune_memory() -> int:
    with get_session() as session:
        _cleanup_expired_memory(session)
    return 0


@celery_app.task(name="worker.privacy_purge")
def privacy_purge() -> int:
    with get_session() as session:
        result = privacy.purge_expired_conversation_data(session)
        vision_result = privacy.purge_expired_vision_data(session)
        return (
            result["deleted_transcript_segments"]
            + result["deleted_summaries"]
            + vision_result["deleted_vision_observations"]
            + vision_result["deleted_vision_snapshots"]
        )


@celery_app.task(name="worker.check_followups")
def check_followups() -> int:
    now = datetime.utcnow()
    with get_session() as session:
        followups = (
            session.query(models.FollowUp)
            .filter(
                models.FollowUp.status == models.FollowUpStatus.OPEN,
                models.FollowUp.due_at <= now,
            )
            .all()
        )
        for followup in followups:
            followup.status = models.FollowUpStatus.REMINDED
            followup.updated_at = now
            session.add(followup)
    return len(followups)


@celery_app.task(name="worker.vault_ingest")
def vault_ingest() -> int:
    watch_path = os.getenv("VAULT_WATCH_PATH")
    if not watch_path:
        return 0
    now = datetime.utcnow()
    with get_session() as session:
        owner_id = knowledge_vault.resolve_owner_id(session)
        if not owner_id:
            return 0
        root = Path(watch_path)
        root.mkdir(parents=True, exist_ok=True)
        assets = knowledge_vault.ingest_watch_path(session, owner_id, watch_path)
        if assets:
            session.add(
                models.AuditLog(
                    actor_id=owner_id,
                    action=f"vault_ingest_batch:{len(assets)}",
                    path=watch_path,
                    method="WATCH",
                    created_at=now,
                )
            )
        return len(assets)


@celery_app.task(name="worker.proactive_planning")
def proactive_planning() -> int:
    now = datetime.utcnow()
    checkpoints = _parse_checkpoints(os.getenv("LEAVE_ALERT_CHECKPOINTS", "60,30,15"))
    late_threshold = int(os.getenv("LEAVE_ALERT_LATE_THRESHOLD", "5"))
    lookahead_minutes = int(os.getenv("LEAVE_ALERT_LOOKAHEAD", "360"))
    try:
        provider = get_maps_provider()
    except Exception:
        provider = None

    with get_session() as session:
        users = session.query(models.User).all()
        total_cards = 0
        for user in users:
            account = (
                session.query(models.OAuthAccount)
                .filter(
                    models.OAuthAccount.user_id == user.id,
                    models.OAuthAccount.provider == "google",
                )
                .first()
            )
            if not account or not provider:
                continue
            location = (
                session.query(models.UserLocation)
                .filter(models.UserLocation.user_id == user.id)
                .first()
            )
            if not location:
                continue
            profile = (
                session.query(models.MobilityProfile)
                .filter(models.MobilityProfile.user_id == user.id)
                .first()
            )
            mode = profile.default_mode if profile else "walk"
            buffer_minutes = profile.buffer_minutes if profile else 10

            calendar = GoogleCalendarClient(decrypt(account.access_token_enc))
            window_end = now + timedelta(minutes=lookahead_minutes)
            events = calendar.list(now.isoformat() + "Z", window_end.isoformat() + "Z")
            if not events:
                continue

            _ack_cards(session, user.id)
            origin = f"{location.latitude},{location.longitude}"
            plan = proactive.orchestrate_plan(
                events=events,
                provider=provider,
                origin=origin,
                mode=mode,
                buffer_minutes=buffer_minutes,
                now=now,
                checkpoints=checkpoints,
                late_threshold=late_threshold,
            )
            for entry in plan.events:
                event = entry.event
                _create_hud_card(
                    session,
                    user.id,
                    "next_event",
                    {
                        "event_id": event.id,
                        "title": event.title,
                        "start": event.start,
                        "location": event.location,
                    },
                    priority=70,
                )
                total_cards += 1

                if entry.leave_alert:
                    alert = entry.leave_alert
                    leave_payload = {
                        "event_id": event.id,
                        "leave_by_time": alert.leave_time.isoformat(),
                        "eta_minutes": alert.eta_minutes,
                        "buffer_minutes": alert.buffer_minutes,
                        "mode": alert.mode,
                        "voice": _leave_voice_message(event, alert),
                    }
                    if alert.late_risk:
                        leave_payload["late_risk"] = True
                        leave_payload["actions"] = ["call", "reschedule_draft"]
                    _create_hud_card(session, user.id, "leave_time", leave_payload, priority=90)
                    total_cards += 1

                    _create_hud_card(
                        session,
                        user.id,
                        "route_summary",
                        {
                            "event_id": event.id,
                            "checkpoints": alert.checkpoints,
                            "summary": alert.route.summary if alert.route else None,
                            "steps": alert.route.steps if alert.route else None,
                        },
                        priority=60,
                    )
                    total_cards += 1

                if entry.question:
                    _create_hud_card(
                        session,
                        user.id,
                        "proactive_question",
                        {
                            "event_id": event.id,
                            "text": entry.question.text,
                            "remind_at": entry.question.remind_at.isoformat()
                            if entry.question.remind_at
                            else None,
                        },
                        priority=80,
                    )
                    total_cards += 1

            for adjustment in plan.adjustments:
                _create_hud_card(
                    session,
                    user.id,
                    "plan_adjustment",
                    {
                        "event_id": adjustment.event_id,
                        "reason": adjustment.reason,
                        "suggestion": adjustment.suggestion,
                    },
                    priority=75,
                )
                total_cards += 1
    return total_cards


@celery_app.task(name="worker.world_state_snapshot")
def world_state_snapshot() -> int:
    aggregator = WorldStateAggregator()
    with get_session() as session:
        users = session.query(models.User).all()
        count = 0
        for user in users:
            aggregator.create_snapshot(session, user)
            count += 1
    return count


@celery_app.task(name="worker.attention_engine_tick")
def attention_engine_tick() -> int:
    engine = AttentionEngine()
    with get_session() as session:
        users = session.query(models.User).all()
        count = 0
        for user in users:
            snapshot = (
                session.query(models.WorldStateSnapshot)
                .filter(models.WorldStateSnapshot.user_id == user.id)
                .order_by(models.WorldStateSnapshot.ts.desc())
                .first()
            )
            if not snapshot:
                continue
            work_style = (
                session.query(models.WorkStyleProfile)
                .filter(models.WorkStyleProfile.user_id == user.id)
                .first()
            )
            policy = _get_or_create_notification_policy(session, user.id)
            truth_pref = _get_or_create_truth_preference(session, user.id, "attention")
            decisions = engine.evaluate(snapshot, work_style, truth_pref, policy)
            for decision in decisions:
                if decision.decision_type == models.AttentionDecisionType.SILENT:
                    continue
                if decision.reason == "overload_risk" and _is_throttled(
                    session,
                    user.id,
                    decision.reason,
                    policy.overload_cooldown_minutes,
                ):
                    continue
                record = models.AttentionDecision(
                    user_id=user.id,
                    snapshot_id=snapshot.id,
                    decision_type=decision.decision_type,
                    channel=decision.channel,
                    message=decision.message,
                    reason=decision.reason,
                    urgency_score=decision.urgency_score,
                    requires_ack=decision.requires_ack,
                    status=models.AttentionDecisionStatus.PENDING,
                )
                session.add(record)
                session.flush()
                if record.channel == models.AttentionChannel.HUD:
                    _create_attention_hud_card(session, user.id, record)
                event_bus.publish(
                    "attention_decision",
                    {
                        "decision_id": record.id,
                        "channel": record.channel.value,
                        "type": record.decision_type.value,
                        "urgency_score": record.urgency_score,
                    },
                )
                count += 1
            coaching_session = _maybe_create_coaching_session(session, user.id)
            if coaching_session:
                decision = models.AttentionDecision(
                    user_id=user.id,
                    snapshot_id=snapshot.id,
                    decision_type=models.AttentionDecisionType.ASK,
                    channel=models.AttentionChannel.HUD,
                    message=coaching.COACHING_QUESTION,
                    reason="coaching_moment",
                    urgency_score=60,
                    requires_ack=True,
                    status=models.AttentionDecisionStatus.PENDING,
                )
                session.add(decision)
                session.flush()
                coaching_session.attention_decision_id = decision.id
                session.add(coaching_session)
                _create_attention_hud_card(session, user.id, decision)
                event_bus.publish(
                    "attention_decision",
                    {
                        "decision_id": decision.id,
                        "channel": decision.channel.value,
                        "type": decision.decision_type.value,
                        "urgency_score": decision.urgency_score,
                    },
                )
                count += 1
        return count


@celery_app.task(name="worker.user_model_weekly_report")
def user_model_weekly_report() -> int:
    with get_session() as session:
        users = session.query(models.User).all()
        count = 0
        for user in users:
            report = user_model.build_weekly_report(session, user.id)
            payload = {
                "summary": report,
                "generated_at": datetime.utcnow().isoformat(),
            }
            session.add(
                models.HudCard(
                    user_id=user.id,
                    card_type="user_model_report",
                    payload_json=payload,
                    priority=65,
                    status=models.HudCardStatus.ACTIVE,
                )
            )
            event_bus.publish("user_model_report", {"user_id": user.id})
            count += 1
        return count


@celery_app.task(name="worker.firetv_command")
def firetv_command(user_id: int, payload: dict) -> str:
    with get_session() as session:
        user = session.get(models.User, user_id)
        if not user:
            return "missing_user"
        config = (
            session.query(models.HomeAssistantConfig)
            .filter(models.HomeAssistantConfig.user_id == user_id)
            .first()
        )
        if not config:
            return "missing_config"
        client = home_assistant.HomeAssistantClient(config.base_url, vault.read_secret(config.token_enc))
        entity_id = payload.get("entity_id")
        parameters = payload.get("parameters") or {}
        context = {
            "activity": payload.get("activity"),
            "time_of_day": firetv.resolve_time_of_day(),
        }
        try:
            calls = firetv.build_firetv_calls(payload.get("command", ""), parameters, entity_id, context)
        except ValueError:
            return "invalid_command"
        for call in calls:
            client.call_service(call["domain"], call["service"], call["payload"])
        redacted = approvals.redact_payload(payload)
        session.add(
            models.AuditLog(
                actor_id=user_id,
                action=f"firetv_command:worker:{json.dumps(redacted, sort_keys=True)}",
                path="worker.firetv_command",
                method="CELERY",
            )
        )
        return "ok"


@celery_app.task(name="worker.backup_run")
def backup_run(user_id: int) -> str:
    with get_session() as session:
        snapshot = backup_orchestrator.run_backup(session, user_id)
        return snapshot.backup_id


@celery_app.task(name="worker.backup_restore")
def backup_restore(user_id: int, backup_id: str) -> str:
    with get_session() as session:
        backup_orchestrator.restore_backup(session, user_id, backup_id)
        return backup_id


def _get_or_create_notification_policy(session, user_id: int) -> models.NotificationPolicy:
    policy = (
        session.query(models.NotificationPolicy)
        .filter(models.NotificationPolicy.user_id == user_id)
        .first()
    )
    if policy:
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    session.add(policy)
    session.flush()
    return policy


def _get_or_create_truth_preference(
    session,
    user_id: int,
    category: str,
) -> models.TruthConsentPreference:
    preference = (
        session.query(models.TruthConsentPreference)
        .filter(
            models.TruthConsentPreference.user_id == user_id,
            models.TruthConsentPreference.category == category,
        )
        .first()
    )
    if preference:
        return preference
    preference = models.TruthConsentPreference(
        user_id=user_id,
        category=category,
        mode=models.TruthConsentMode.ALWAYS_ASK,
        updated_at=datetime.utcnow(),
    )
    session.add(preference)
    session.flush()
    return preference


def _is_throttled(session, user_id: int, reason: str, cooldown_minutes: int) -> bool:
    if cooldown_minutes <= 0:
        return False
    latest = (
        session.query(models.AttentionDecision)
        .filter(
            models.AttentionDecision.user_id == user_id,
            models.AttentionDecision.reason == reason,
        )
        .order_by(models.AttentionDecision.created_at.desc())
        .first()
    )
    if not latest:
        return False
    delta = datetime.utcnow() - latest.created_at
    return delta.total_seconds() < cooldown_minutes * 60


def _create_attention_hud_card(
    session,
    user_id: int,
    decision: models.AttentionDecision,
) -> None:
    payload = {
        "decision_id": decision.id,
        "message": decision.message,
        "reason": decision.reason,
        "urgency_score": decision.urgency_score,
        "requires_ack": decision.requires_ack,
        "channel": decision.channel.value,
        "type": decision.decision_type.value,
    }
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type="attention",
            payload_json=payload,
            priority=min(100, 40 + decision.urgency_score),
            status=models.HudCardStatus.ACTIVE,
        )
    )


def _maybe_create_coaching_session(session, user_id: int) -> models.CoachingSession | None:
    existing = (
        session.query(models.CoachingSession)
        .filter(
            models.CoachingSession.user_id == user_id,
            models.CoachingSession.consent_status == models.CoachingConsentStatus.PENDING,
        )
        .first()
    )
    if existing:
        return None
    moment = coaching.detect_coaching_moment(session, user_id)
    if not moment:
        return None
    record = models.CoachingSession(
        user_id=user_id,
        category=models.CoachingCategory(moment["category"]),
        question=coaching.COACHING_QUESTION,
        evidence_json=moment["evidence"],
        consent_status=models.CoachingConsentStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(record)
    session.flush()
    return record


def _parse_checkpoints(value: str) -> list[int]:
    checkpoints = []
    for part in value.split(","):
        part = part.strip()
        if part.isdigit():
            checkpoints.append(int(part))
    return checkpoints or [60, 30, 15]


def _ack_cards(session, user_id: int) -> None:
    session.query(models.HudCard).filter(
        models.HudCard.user_id == user_id,
        models.HudCard.status == models.HudCardStatus.ACTIVE,
        models.HudCard.card_type.in_(
            ["next_event", "leave_time", "route_summary", "proactive_question", "plan_adjustment"]
        ),
    ).update({"status": models.HudCardStatus.ACKED})


def _create_hud_card(
    session,
    user_id: int,
    card_type: str,
    payload: dict,
    priority: int = 50,
) -> None:
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type=card_type,
            payload_json=payload,
            priority=priority,
            status=models.HudCardStatus.ACTIVE,
        )
    )


def _leave_voice_message(event: CalendarEvent, alert: proactive.LeaveAlert) -> str:
    start_time = datetime.fromisoformat(event.start.replace("Z", "+00:00")).strftime("%H:%M")
    return f"Leave by {alert.leave_time.strftime('%H:%M')} for {event.title} at {start_time}."
