from __future__ import annotations

import os
from celery import Celery
from sqlalchemy.orm import Session

from datetime import datetime, timedelta

import json
from pathlib import Path

from libs.core import approvals, backup_orchestrator, coaching, firetv, home_assistant, knowledge_vault, models, privacy, proactive, user_model, vault, email_triage, google_oauth, proactive_attention
from libs.core.calendar_tools import CalendarEvent
from libs.core.crypto import decrypt
from libs.core.google_calendar_client import GoogleCalendarClient
from libs.core.gmail_client import GmailClient
from libs.core.maps import get_maps_provider
from libs.core.executor import execute_plan, _cleanup_expired_memory
from libs.core.attention_engine import AttentionEngine
from libs.core.world import WorldStateAggregator
from libs.core.world import email_history as world_email_history
from libs.core.world import file_indexer as world_file_indexer
from libs.core.world import image_indexer as world_image_indexer
from libs.core.database import get_session

from apps.api.app.diagnostics import build_diagnostics
from apps.api.app.event_bus import event_bus
from apps.api.app.runtime_overrides import set_runtime_env_override
from apps.api.app.routers.assistant_command import _run_assistant_command

ACTIVE_MISSION_PREFIX = "assistant_active_mission:"

BROKER_URL = os.getenv("CELERY_BROKER_URL", "redis://redis:6379/0")
BACKEND_URL = os.getenv("CELERY_RESULT_BACKEND", "redis://redis:6379/0")

celery_app = Celery("jarvis-worker", broker=BROKER_URL, backend=BACKEND_URL)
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
    "attention_proactive_tick": {
        "task": "worker.attention_proactive_tick",
        "schedule": float(os.getenv("ATTENTION_PROACTIVE_INTERVAL", "60")),
    },
    "user_model_weekly_report": {
        "task": "worker.user_model_weekly_report",
        "schedule": float(os.getenv("USER_MODEL_WEEKLY_INTERVAL", "604800")),
    },
    "privacy_purge": {
        "task": "worker.privacy_purge",
        "schedule": float(os.getenv("PRIVACY_PURGE_INTERVAL", "86400")),
    },
    "world_email_autolearn": {
        "task": "worker.world_email_autolearn",
        "schedule": float(os.getenv("WORLD_EMAIL_AUTOINDEX_INTERVAL", "1800")),
    },
    "adaptive_policy_auto_review": {
        "task": "worker.adaptive_policy_auto_review",
        "schedule": float(os.getenv("ADAPTIVE_POLICY_AUTO_REVIEW_INTERVAL", "86400")),
    },
    "mission_resume_tick": {
        "task": "worker.mission_resume_tick",
        "schedule": float(os.getenv("MISSION_RESUME_INTERVAL", "60")),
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


@celery_app.task(name="worker.mission_resume_tick")
def mission_resume_tick() -> dict:
    enabled = os.getenv("MISSION_RESUME_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    if not enabled:
        return {"scanned": 0, "resumed": 0, "skipped": 0, "failed": 0, "status": "disabled"}
    max_resumes = max(1, min(50, int(os.getenv("MISSION_RESUME_MAX_PER_TICK", "10"))))
    min_age_seconds = max(10, min(3600, int(os.getenv("MISSION_RESUME_MIN_AGE_SECONDS", "45"))))
    now_ts = int(datetime.utcnow().timestamp())
    resumed = 0
    failed = 0
    scanned = 0
    skipped = 0
    with get_session() as session:
        mission_rows = (
            session.query(models.Setting)
            .filter(models.Setting.key.like(f"{ACTIVE_MISSION_PREFIX}%"))
            .all()
        )
        for row in mission_rows:
            scanned += 1
            if resumed >= max_resumes:
                skipped += 1
                continue
            user_id = _mission_user_id_from_key(row.key)
            if user_id is None:
                skipped += 1
                continue
            mission = _parse_mission_payload(row.value)
            if not mission:
                skipped += 1
                continue
            if str(mission.get("status") or "").strip().lower() != "accepted":
                skipped += 1
                continue
            updated = int(mission.get("updated_at_unix") or 0)
            if updated and (now_ts - updated) < min_age_seconds:
                skipped += 1
                continue
            goal_text = str(mission.get("goal_text") or "").strip()
            if not goal_text:
                skipped += 1
                continue
            user = session.get(models.User, user_id)
            if not user or not bool(user.is_active):
                skipped += 1
                continue
            try:
                _run_assistant_command(
                    {
                        "text": goal_text,
                        "sync": True,
                        "channel": "worker",
                        "response_language": "de",
                    },
                    session,
                    user,
                    None,
                )
                resumed += 1
            except Exception as exc:  # noqa: BLE001
                failed += 1
                mission["status"] = "blocked"
                mission["phase"] = "complete"
                mission["blocker"] = f"worker_resume_error:{type(exc).__name__}"
                mission["updated_at_unix"] = now_ts
                row.value = json.dumps(mission, ensure_ascii=True, separators=(",", ":"))
                session.add(row)
    return {"scanned": scanned, "resumed": resumed, "skipped": skipped, "failed": failed, "status": "ok"}


def _mission_user_id_from_key(key: str | None) -> int | None:
    raw = str(key or "").strip()
    if not raw.startswith(ACTIVE_MISSION_PREFIX):
        return None
    suffix = raw[len(ACTIVE_MISSION_PREFIX) :].strip()
    try:
        return int(suffix)
    except Exception:
        return None


def _parse_mission_payload(value: str | None) -> dict | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    return parsed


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
        owner = session.get(models.User, owner_id)
        if not owner:
            return 0
        root = Path(watch_path)
        root.mkdir(parents=True, exist_ok=True)
        assets = knowledge_vault.ingest_watch_path(session, owner_id, watch_path)
        if assets:
            for asset in assets:
                world_file_indexer.enrich_asset_knowledge(session, owner, asset)
            world_image_indexer.assign_faces(session, owner)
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



def _email_triage_cleanup(session, user: models.User, query: str = "in:inbox", limit: int = 8) -> dict:
    accounts = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .order_by(models.OAuthAccount.created_at.desc(), models.OAuthAccount.id.desc())
        .all()
    )
    if not accounts:
        return {"processed": 0, "deleted": 0, "archived": 0}
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        return {"processed": 0, "deleted": 0, "archived": 0}
    deleted = 0
    archived = 0
    processed = 0
    for account in accounts:
        try:
            access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
        except Exception:
            continue
        client = GmailClient(access_token)
        try:
            messages = client.search(query, max_results=limit)[:limit]
        except Exception:
            continue
        triaged = email_triage.triage_inbox(session, user, messages, user.email)
        processed += len(messages)
        for message, decision in triaged:
            if decision.action == "delete" and decision.confidence >= 0.85 and decision.category in {"spam", "newsletter"}:
                client.trash_message(message.id)
                deleted += 1
            elif decision.action == "archive" and decision.category in {"low", "medium"}:
                client.archive_message(message.id)
                archived += 1
    return {"processed": processed, "deleted": deleted, "archived": archived}


@celery_app.task(name="worker.world_email_autolearn")
def world_email_autolearn() -> dict:
    enabled = os.getenv("WORLD_EMAIL_AUTOINDEX_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    if not enabled:
        return {"users": 0, "imported": 0, "processed": 0, "deleted": 0, "archived": 0}
    base_import_limit = int(os.getenv("WORLD_EMAIL_AUTOINDEX_LIMIT", "500"))
    max_import_limit = int(os.getenv("WORLD_EMAIL_AUTOINDEX_MAX_LIMIT", "10000"))
    backfill_step = int(os.getenv("WORLD_EMAIL_AUTOINDEX_BACKFILL_STEP", "500"))
    triage_limit = int(os.getenv("WORLD_EMAIL_TRIAGE_LIMIT", "250"))
    triage_query = os.getenv("WORLD_EMAIL_TRIAGE_QUERY", "in:anywhere")
    with get_session() as session:
        users = session.query(models.User).all()
        totals = {"users": 0, "imported": 0, "processed": 0, "deleted": 0, "archived": 0, "autolimit_raised": 0}
        for user in users:
            totals["users"] += 1
            import_limit = _current_email_import_limit(
                session=session,
                user_id=user.id,
                base_limit=base_import_limit,
                max_limit=max_import_limit,
            )
            try:
                stats = world_email_history.index_email_history(session, user, limit=import_limit)
                totals["imported"] += int(getattr(stats, "inserted", 0))
                if int(getattr(stats, "inserted", 0)) == 0 and import_limit < max_import_limit:
                    next_limit = min(max_import_limit, import_limit + backfill_step)
                    if next_limit != import_limit:
                        _save_email_import_limit(session, user.id, next_limit)
                        totals["autolimit_raised"] += 1
                elif int(getattr(stats, "inserted", 0)) > 0 and import_limit > base_import_limit:
                    # Keep higher limit for continuity unless explicitly reset.
                    _save_email_import_limit(session, user.id, import_limit)
                session.commit()
            except Exception:
                session.rollback()
                pass
            try:
                cleanup = _email_triage_cleanup(session, user, query=triage_query, limit=triage_limit)
                totals["processed"] += int(cleanup.get("processed", 0))
                totals["deleted"] += int(cleanup.get("deleted", 0))
                totals["archived"] += int(cleanup.get("archived", 0))
                session.commit()
            except Exception:
                session.rollback()
                continue
        return totals


def _email_import_limit_key(user_id: int) -> str:
    return f"world_email_import_limit:{user_id}"


def _current_email_import_limit(session: Session, user_id: int, base_limit: int, max_limit: int) -> int:
    limit = max(1, min(base_limit, max_limit))
    row = session.query(models.Setting).filter(models.Setting.key == _email_import_limit_key(user_id)).first()
    if not row or not row.value:
        return limit
    try:
        parsed = int(str(row.value).strip())
    except ValueError:
        return limit
    return max(1, min(parsed, max_limit))


def _save_email_import_limit(session: Session, user_id: int, limit: int) -> None:
    value = str(int(limit))
    key = _email_import_limit_key(user_id)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = value
        session.add(row)
        return
    session.add(models.Setting(key=key, value=value))


def _adaptive_policy_auto_review_key(user_id: int) -> str:
    return f"adaptive_policy_auto_review_last:{int(user_id)}"


def _save_adaptive_policy_auto_review(session: Session, user_id: int, payload: dict) -> None:
    key = _adaptive_policy_auto_review_key(user_id)
    compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = compact
        session.add(row)
        return
    session.add(models.Setting(key=key, value=compact))


@celery_app.task(name="worker.adaptive_policy_auto_review")
def adaptive_policy_auto_review() -> dict:
    auto_apply_enabled = str(os.getenv("ADAPTIVE_POLICY_AUTO_APPLY_ENABLED", "false")).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    min_confidence = _float_env("ADAPTIVE_POLICY_AUTO_APPLY_MIN_CONFIDENCE", 0.75, min_value=0.0, max_value=1.0)
    allowed_profiles = _csv_set_env(
        "ADAPTIVE_POLICY_AUTO_APPLY_ALLOWED_PROFILES",
        {"strict_safety", "balanced"},
    )
    summary = {
        "users": 0,
        "applied": 0,
        "skipped": 0,
        "auto_apply_enabled": auto_apply_enabled,
    }
    with get_session() as session:
        users = session.query(models.User).filter(models.User.role == models.UserRole.OWNER).all()
        for user in users:
            summary["users"] += 1
            report = build_diagnostics(session, user)
            readiness = report.get("autonomy_operational_readiness") or {}
            tuning = readiness.get("adaptive_tuning") or {}
            profile = str(tuning.get("target_profile") or "").strip().lower()
            confidence = float(tuning.get("confidence") or 0.0)
            recommended_env = tuning.get("recommended_env") or {}
            should_apply = (
                auto_apply_enabled
                and profile in allowed_profiles
                and confidence >= min_confidence
                and isinstance(recommended_env, dict)
                and bool(recommended_env)
            )
            if should_apply:
                applied_env = 0
                for key, value in recommended_env.items():
                    key_norm = str(key or "").strip()
                    if not key_norm.startswith("JARVIS_ADAPTIVE_POLICY_"):
                        continue
                    set_runtime_env_override(session, key_norm, str(value or "").strip())
                    applied_env += 1
                if applied_env > 0:
                    summary["applied"] += 1
                    _save_adaptive_policy_auto_review(
                        session,
                        user.id,
                        {
                            "status": "applied",
                            "target_profile": profile or "unknown",
                            "confidence": round(confidence, 2),
                            "auto_apply_enabled": auto_apply_enabled,
                            "applied_keys": applied_env,
                            "reason": str(tuning.get("reason") or ""),
                            "reviewed_at": datetime.utcnow().isoformat(),
                        },
                    )
                    _create_hud_card(
                        session,
                        user.id,
                        "adaptive_policy_applied",
                        {
                            "title": "Adaptive Policy Auto-Apply",
                            "target_profile": profile,
                            "confidence": round(confidence, 2),
                            "applied_keys": applied_env,
                            "mode": "auto",
                        },
                        priority=64,
                    )
                    session.add(
                        models.AuditLog(
                            actor_id=user.id,
                            action=f"adaptive_policy_auto_apply:{profile}",
                            path="worker.adaptive_policy_auto_review",
                            method="CELERY",
                            created_at=datetime.utcnow(),
                        )
                    )
                    continue
            summary["skipped"] += 1
            _save_adaptive_policy_auto_review(
                session,
                user.id,
                {
                    "status": "skipped",
                    "target_profile": profile or "unknown",
                    "confidence": round(confidence, 2),
                    "auto_apply_enabled": auto_apply_enabled,
                    "reason": str(tuning.get("reason") or ""),
                    "reviewed_at": datetime.utcnow().isoformat(),
                },
            )
            _create_hud_card(
                session,
                user.id,
                "adaptive_policy_review",
                {
                    "title": "Adaptive Policy Review",
                    "target_profile": profile or "unknown",
                    "confidence": round(confidence, 2),
                    "auto_apply_enabled": auto_apply_enabled,
                    "reason": str(tuning.get("reason") or ""),
                },
                priority=52,
            )
            session.add(
                models.AuditLog(
                    actor_id=user.id,
                    action=f"adaptive_policy_review_skipped:{profile or 'unknown'}",
                    path="worker.adaptive_policy_auto_review",
                    method="CELERY",
                    created_at=datetime.utcnow(),
                )
            )
    return summary

@celery_app.task(name="worker.world_state_snapshot")
def world_state_snapshot() -> int:
    aggregator = WorldStateAggregator()
    with get_session() as session:
        users = session.query(models.User).all()
        count = 0
        for user in users:
            aggregator.create_snapshot(session, user)
            cleanup = _email_triage_cleanup(session, user)
            if cleanup.get("processed"):
                session.add(
                    models.AuditLog(
                        actor_id=user.id,
                        action="email_triage_cleanup",
                        path="worker.world_state_snapshot",
                        method="CELERY",
                        created_at=datetime.utcnow(),
                    )
                )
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


@celery_app.task(name="worker.attention_proactive_tick")
def attention_proactive_tick() -> int:
    now = datetime.utcnow()
    with get_session() as session:
        users = session.query(models.User).all()
        delivered = 0
        for user in users:
            policy = _get_or_create_notification_policy(session, user.id)
            proactive_attention.ensure_policy_defaults(policy)
            session.add(policy)
            signals = proactive_attention.collect_signals(session, user, now=now)
            decisions = proactive_attention.apply_decision_engine(session, user, policy, signals, now=now)
            for decision in decisions:
                record = proactive_attention.save_decision(session, user.id, decision, now=now)
                if not decision.delivered:
                    continue
                _upsert_attention_hud_card(session, user.id, record)
                payload = record.payload_json or {}
                event_bus.publish(
                    "attention_signal",
                    {
                        "decision_id": record.id,
                        "category": payload.get("category"),
                        "priority": payload.get("priority"),
                        "title": payload.get("title"),
                        "message": record.message,
                        "dedupe_key": payload.get("dedupe_key"),
                        "voice_hint": payload.get("voice_hint", False),
                        "channel": record.channel.value,
                    },
                )
                delivered += 1
        return delivered


def _upsert_attention_hud_card(
    session: Session,
    user_id: int,
    decision: models.AttentionDecision,
) -> None:
    payload = decision.payload_json or {}
    dedupe_key = payload.get("dedupe_key")
    existing_card = None
    if dedupe_key:
        cards = (
            session.query(models.HudCard)
            .filter(
                models.HudCard.user_id == user_id,
                models.HudCard.card_type == "attention",
                models.HudCard.status == models.HudCardStatus.ACTIVE,
            )
            .order_by(models.HudCard.created_at.desc())
            .limit(100)
            .all()
        )
        for card in cards:
            card_payload = card.payload_json or {}
            if card_payload.get("dedupe_key") == dedupe_key:
                existing_card = card
                break
    hud_payload = {
        "decision_id": decision.id,
        "category": payload.get("category"),
        "priority": payload.get("priority"),
        "title": payload.get("title"),
        "message": decision.message,
        "dedupe_key": dedupe_key,
        "voice_hint": payload.get("voice_hint", False),
        "suggested_actions": payload.get("suggested_actions", []),
    }
    priority = min(100, 40 + int(decision.urgency_score))
    if existing_card:
        existing_card.payload_json = hud_payload
        existing_card.priority = priority
        session.add(existing_card)
        return
    session.add(
        models.HudCard(
            user_id=user_id,
            card_type="attention",
            payload_json=hud_payload,
            priority=priority,
            status=models.HudCardStatus.ACTIVE,
        )
    )




@celery_app.task(name="worker.attention_suggestions_tick")
def attention_suggestions_tick() -> int:
    now = datetime.utcnow()
    aggregator = WorldStateAggregator()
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
            if not snapshot or (now - snapshot.ts).total_seconds() > 600:
                snapshot = aggregator.create_snapshot(session, user, now=now)

            suggestions = []
            suggestions.extend(_suggest_next_event(session, user, snapshot, now))
            suggestions.extend(_suggest_inbox(session, user, snapshot))
            suggestions.extend(_suggest_overdue_followups(session, user, now))
            suggestions.extend(_suggest_paper_trading_risk(session, user, now))

            for suggestion in suggestions:
                if _recent_duplicate(session, user.id, suggestion["reason"], suggestion["message"], 30):
                    continue
                decision = models.AttentionDecision(
                    user_id=user.id,
                    snapshot_id=snapshot.id if snapshot else None,
                    decision_type=models.AttentionDecisionType.NOTIFY,
                    channel=models.AttentionChannel.HUD,
                    message=suggestion["message"],
                    reason=suggestion["reason"],
                    urgency_score=suggestion["urgency"],
                    requires_ack=False,
                    status=models.AttentionDecisionStatus.PENDING,
                    payload_json=suggestion.get("payload"),
                )
                session.add(decision)
                session.flush()
                _create_attention_hud_card(session, user.id, decision)
                event_bus.publish(
                    "attention_suggestion",
                    {
                        "decision_id": decision.id,
                        "reason": decision.reason,
                        "urgency_score": decision.urgency_score,
                    },
                )
                count += 1
        return count


def _recent_duplicate(session, user_id: int, reason: str, message: str, window_minutes: int) -> bool:
    since = datetime.utcnow() - timedelta(minutes=window_minutes)
    existing = (
        session.query(models.AttentionDecision)
        .filter(
            models.AttentionDecision.user_id == user_id,
            models.AttentionDecision.reason == reason,
            models.AttentionDecision.message == message,
            models.AttentionDecision.created_at >= since,
            models.AttentionDecision.status == models.AttentionDecisionStatus.PENDING,
        )
        .order_by(models.AttentionDecision.created_at.desc())
        .first()
    )
    return existing is not None


def _suggest_next_event(session, user: models.User, snapshot: models.WorldStateSnapshot, now: datetime) -> list[dict]:
    events = snapshot.next_events_json or []
    if not events:
        return []
    next_event = _next_upcoming_event(now, events)
    if not next_event:
        return []
    start = _parse_datetime(next_event.get("start"))
    if not start:
        return []
    minutes_until = int((start - now).total_seconds() / 60)
    if minutes_until > 180:
        return []
    title = next_event.get("title") or "next event"
    message = f"Next: {title} at {start.strftime('%H:%M')}."
    payload = {
        "screen": "calendar",
        "event_id": next_event.get("id"),
        "title": title,
        "start": next_event.get("start"),
    }
    urgency = 55

    location = snapshot.location_json or {}
    dest = next_event.get("location")
    if location and dest:
        origin = f"{location.get('lat')},{location.get('lon')}"
        try:
            provider = get_maps_provider()
        except Exception:
            provider = None
        profile = (
            session.query(models.MobilityProfile)
            .filter(models.MobilityProfile.user_id == user.id)
            .first()
        )
        mode = profile.default_mode if profile else "walk"
        buffer_minutes = profile.buffer_minutes if profile else 10
        if provider:
            try:
                eta = provider.eta(origin, dest, mode, now)
                leave_by = start - timedelta(minutes=eta.duration_minutes + buffer_minutes)
                payload.update(
                    {
                        "leave_by": leave_by.isoformat(),
                        "eta_minutes": eta.duration_minutes,
                        "buffer_minutes": buffer_minutes,
                    }
                )
                message = (
                    f"Next: {title} at {start.strftime('%H:%M')}. "
                    f"Leave by {leave_by.strftime('%H:%M')} (ETA {eta.duration_minutes}m + buffer {buffer_minutes}m)."
                )
                urgency = 85 if leave_by <= now + timedelta(minutes=15) else 70
            except Exception:
                pass

    return [
        {
            "message": message,
            "reason": "next_event",
            "urgency": urgency,
            "payload": payload,
        }
    ]


def _suggest_inbox(session, user: models.User, snapshot: models.WorldStateSnapshot) -> list[dict]:
    summary = snapshot.comms_summary_json or {}
    unread = summary.get("unread_total") or 0
    important = summary.get("unread_important_emails") or 0
    important_threads = summary.get("important_threads") or []
    if unread <= 0 and important <= 0:
        return []
    latest = summary.get("latest_unread") or {}
    subject = latest.get("subject") or "(no subject)"
    sender = latest.get("from") or "unknown"
    if important > 0:
        message = f"Important emails: {important}. Latest important from {important_threads[0].get('from') if important_threads else sender}: {important_threads[0].get('subject') if important_threads else subject}."
        urgency = 80 if important >= 2 else 70
        payload = {
            "screen": "email",
            "thread_id": important_threads[0].get("id") if important_threads else latest.get("id"),
            "important_count": important,
        }
        return [
            {
                "message": message,
                "reason": "important_email",
                "urgency": urgency,
                "payload": payload,
            }
        ]
    message = f"Inbox: {unread} unread. Latest from {sender}: {subject}."
    payload = {
        "screen": "email",
        "thread_id": latest.get("id"),
        "unread_total": unread,
    }
    urgency = 50 if unread < 5 else 65
    return [
        {
            "message": message,
            "reason": "inbox_summary",
            "urgency": urgency,
            "payload": payload,
        }
    ]


def _suggest_overdue_followups(session, user: models.User, now: datetime) -> list[dict]:
    followups = (
        session.query(models.FollowUp)
        .filter(
            models.FollowUp.user_id == user.id,
            models.FollowUp.status.in_(
                [models.FollowUpStatus.OPEN, models.FollowUpStatus.REMINDED]
            ),
            models.FollowUp.due_at <= now,
        )
        .order_by(models.FollowUp.due_at.asc())
        .limit(5)
        .all()
    )
    if not followups:
        return []
    message = f"You have {len(followups)} overdue follow-ups."
    payload = {
        "screen": "followups",
        "followup_ids": [f.id for f in followups],
    }
    urgency = 60
    return [
        {
            "message": message,
            "reason": "overdue_followups",
            "urgency": urgency,
            "payload": payload,
        }
    ]


def _suggest_paper_trading_risk(session, user: models.User, now: datetime) -> list[dict]:
    config = (
        session.query(models.TradeConfig)
        .filter(models.TradeConfig.user_id == user.id)
        .first()
    )
    if not config or config.trading_mode != "PAPER":
        return []
    start_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    joined = (
        session.query(models.TradeExecution, models.TradeProposal)
        .join(models.TradeProposal, models.TradeProposal.id == models.TradeExecution.proposal_id)
        .filter(
            models.TradeProposal.user_id == user.id,
            models.TradeExecution.created_at >= start_day,
            models.TradeExecution.paper.is_(True),
        )
        .all()
    )
    if not joined:
        return []
    count = len(joined)
    pnl = 0.0
    for execution, _proposal in joined:
        if execution.realized_pnl is not None:
            pnl += execution.realized_pnl
    risk_flags = []
    if count >= config.max_trades_per_day:
        risk_flags.append("trade_count")
    if pnl <= -abs(config.max_daily_loss):
        risk_flags.append("daily_loss")
    if not risk_flags:
        return []
    reason = " / ".join(risk_flags)
    message = f"Paper trading risk flagged ({reason}). Consider slowing down."
    payload = {
        "screen": "trading",
        "trade_count": count,
        "daily_pnl": pnl,
    }
    return [
        {
            "message": message,
            "reason": "paper_trading_risk",
            "urgency": 75,
            "payload": payload,
        }
    ]


def _next_upcoming_event(now: datetime, events: list[dict]) -> dict | None:
    parsed = []
    for event in events:
        start = _parse_datetime(event.get("start"))
        if start:
            parsed.append((start, event))
    if not parsed:
        return None
    parsed.sort(key=lambda item: item[0])
    for start, event in parsed:
        if start >= now:
            return event
    return parsed[0][1]


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@celery_app.task(name="worker.run_world_index_job")
def run_world_index_job(run_id: int) -> dict:
    with get_session() as session:
        run = session.get(models.WorldIndexRun, run_id)
        if not run:
            return {"status": "missing", "run_id": run_id}
        user = session.get(models.User, run.user_id)
        if not user:
            run.status = "failed"
            run.finished_at = datetime.utcnow()
            run.stats_json = {
                "type": run.index_type,
                "progress_json": {"state": "failed", "percent": 100},
                "error": "missing_user",
            }
            session.add(run)
            return {"status": "missing_user", "run_id": run_id}
        payload = (run.stats_json or {}).get("payload") if isinstance(run.stats_json, dict) else {}
        payload = payload or {}
        run.status = "running"
        run.started_at = datetime.utcnow()
        run.stats_json = {
            "type": run.index_type,
            "progress_json": {"state": "running", "percent": 30},
            "payload": payload,
            "error": None,
        }
        session.add(run)
        session.commit()

        try:
            if run.index_type == "files":
                roots = payload.get("roots") or []
                enable_ocr = bool(payload.get("enable_ocr", False))
                stats = world_file_indexer.index_files(session, user, roots, enable_ocr=enable_ocr)
                result_stats = {
                    "scanned": stats.scanned,
                    "indexed_new": stats.indexed_new,
                    "reindexed": stats.reindexed,
                    "skipped": stats.skipped,
                    "errors": stats.errors,
                }
            elif run.index_type == "email":
                max_messages = int(payload.get("max_messages") or payload.get("limit") or 200)
                stats = world_email_history.index_email_history(session, user, limit=max_messages)
                result_stats = {
                    "fetched": stats.fetched,
                    "inserted": stats.inserted,
                    "skipped": stats.skipped,
                }
            elif run.index_type == "images":
                roots = payload.get("roots") or []
                stats = world_image_indexer.index_images(session, user, roots)
                result_stats = {
                    "scanned": stats.scanned,
                    "indexed_new": stats.indexed_new,
                    "faces_assigned": stats.face_assigned,
                }
            else:
                raise ValueError(f"unsupported_index_type:{run.index_type}")
            run.status = "completed"
            run.finished_at = datetime.utcnow()
            run.stats_json = {
                "type": run.index_type,
                "progress_json": {"state": "completed", "percent": 100, "stats": result_stats},
                "payload": payload,
                "stats": result_stats,
                "error": None,
            }
            session.add(run)
            return {"status": "completed", "run_id": run_id, "stats": result_stats}
        except Exception as exc:  # noqa: BLE001
            session.rollback()
            run = session.get(models.WorldIndexRun, run_id)
            if run:
                run.status = "failed"
                run.finished_at = datetime.utcnow()
                run.stats_json = {
                    "type": run.index_type,
                    "progress_json": {"state": "failed", "percent": 100},
                    "payload": payload,
                    "error": str(exc),
                }
                session.add(run)
            return {"status": "failed", "run_id": run_id, "error": str(exc)}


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
        proactive_attention.ensure_policy_defaults(policy)
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    proactive_attention.ensure_policy_defaults(policy)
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


def _csv_set_env(name: str, default: set[str]) -> set[str]:
    raw = os.getenv(name)
    if raw is None:
        return {str(item).strip().lower() for item in default if str(item).strip()}
    values = {part.strip().lower() for part in str(raw).split(",") if part.strip()}
    return values or {str(item).strip().lower() for item in default if str(item).strip()}


def _float_env(name: str, default: float, *, min_value: float, max_value: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return float(default)
    try:
        value = float(str(raw).strip())
    except Exception:
        value = float(default)
    return max(min_value, min(max_value, value))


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




