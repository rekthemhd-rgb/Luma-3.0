import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_proactive_attention.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.proactive_attention import (
    AttentionSignal,
    apply_decision_engine,
    collect_signals,
    save_decision,
    ActionSpecLite,
    DeliveryDecision,
)

Base.metadata.create_all(bind=engine)


def _ensure_user(email: str = "proactive@example.com") -> models.User:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        if user:
            return user
        user = models.User(email=email, hashed_password="x", role=models.UserRole.OWNER, is_active=True)
        session.add(user)
        session.flush()
        return user


def _policy(user_id: int) -> models.NotificationPolicy:
    return models.NotificationPolicy(
        user_id=user_id,
        enabled=True,
        quiet_hours_json={"start": "22:00", "end": "07:30", "timezone": "UTC"},
        max_notifications_per_hour=4,
        max_notifications_per_day=20,
        per_channel_json={"hud": True, "mobile_push": True, "voice_hint": True},
        cooldowns_json={"calendar": 15, "email": 60, "trading": 120, "system": 10},
        categories_enabled_json={
            "calendar": True,
            "email": True,
            "trading": True,
            "files": True,
            "system": True,
            "health": True,
        },
        minimum_priority_to_notify=0,
    )


def test_quiet_hours_suppress_low_priority():
    user = _ensure_user("quiet-hours@example.com")
    signal = AttentionSignal(
        id="sig-quiet-1",
        category="calendar",
        priority=1,
        title="Event",
        message="Event soon",
        suggested_actions=[],
        expires_at=datetime(2026, 1, 1, 23, 45, 0),
        dedupe_key="calendar:e1:45",
    )
    with get_session() as session:
        policy = _policy(user.id)
        decisions = apply_decision_engine(
            session,
            user,
            policy,
            [signal],
            now=datetime(2026, 1, 1, 23, 30, 0),
        )
        assert len(decisions) == 1
        assert decisions[0].queued_for_quiet_hours is True
        assert decisions[0].delivered is False


def test_cooldown_prevents_duplicates():
    user = _ensure_user("cooldown@example.com")
    with get_session() as session:
        decision = models.AttentionDecision(
            user_id=user.id,
            decision_type=models.AttentionDecisionType.NOTIFY,
            channel=models.AttentionChannel.HUD,
            message="Duplicate",
            reason="attention:email",
            urgency_score=45,
            payload_json={
                "attention_signal": True,
                "dedupe_key": "email:batch:2026-01-01",
                "delivered_at": "2026-01-01T12:00:00+00:00",
            },
            requires_ack=False,
            status=models.AttentionDecisionStatus.PENDING,
            created_at=datetime(2026, 1, 1, 12, 0, 0),
        )
        session.add(decision)

    signal = AttentionSignal(
        id="sig-email-1",
        category="email",
        priority=1,
        title="Email batch",
        message="Important unread emails",
        suggested_actions=[],
        expires_at=datetime(2026, 1, 1, 13, 0, 0),
        dedupe_key="email:batch:2026-01-01",
    )
    with get_session() as session:
        policy = _policy(user.id)
        decisions = apply_decision_engine(
            session,
            user,
            policy,
            [signal],
            now=datetime(2026, 1, 1, 12, 10, 0),
        )
        assert decisions == []


def test_calendar_event_creates_signal(monkeypatch):
    monkeypatch.setenv("ATTENTION_CALENDAR_WINDOW_MINUTES", "45")
    user = _ensure_user("calendar-signal@example.com")
    now = datetime(2030, 1, 1, 12, 0, 0)
    with get_session() as session:
        session.query(models.WorldStateSnapshot).filter(models.WorldStateSnapshot.user_id == user.id).delete()
        session.query(models.AttentionDecision).filter(models.AttentionDecision.user_id == user.id).delete()
        session.add(
            models.WorldStateSnapshot(
                user_id=user.id,
                ts=now,
                next_events_json=[
                    {
                        "id": "evt-123",
                        "title": "Planning",
                        "start": "2030-01-01T12:30:00Z",
                        "end": "2030-01-01T13:00:00Z",
                    }
                ],
                active_tasks_json=[],
                comms_summary_json={},
                derived_risks_json=[],
            )
        )
    with get_session() as session:
        signals = collect_signals(session, user, now=now)
        calendar = [item for item in signals if item.category == "calendar"]
        assert calendar
        assert calendar[0].dedupe_key == "calendar:evt-123:45"
        assert calendar[0].suggested_actions[0].action_type == "open_calendar_event"


def test_system_failure_creates_priority_3_signal(monkeypatch):
    user = _ensure_user("system-signal@example.com")
    monkeypatch.setattr("libs.core.proactive_attention._http_health", lambda _url: False)
    monkeypatch.setattr("libs.core.proactive_attention._redis_ping", lambda: False)
    with get_session() as session:
        signals = collect_signals(session, user, now=datetime(2026, 1, 1, 12, 0, 0))
        system_signals = [item for item in signals if item.category == "system"]
        assert system_signals
        assert all(item.priority == 3 for item in system_signals)


def test_max_hour_respected():
    user = _ensure_user("max-hour@example.com")
    signal_a = AttentionSignal(
        id="sig-a",
        category="calendar",
        priority=2,
        title="A",
        message="A",
        suggested_actions=[],
        expires_at=datetime(2026, 1, 1, 13, 0, 0),
        dedupe_key="calendar:a:45",
    )
    signal_b = AttentionSignal(
        id="sig-b",
        category="trading",
        priority=2,
        title="B",
        message="B",
        suggested_actions=[],
        expires_at=datetime(2026, 1, 1, 13, 0, 0),
        dedupe_key="trading:risk:2026-01-01",
    )
    with get_session() as session:
        policy = _policy(user.id)
        policy.max_notifications_per_hour = 1
        decisions = apply_decision_engine(
            session,
            user,
            policy,
            [signal_a, signal_b],
            now=datetime(2026, 1, 1, 12, 0, 0),
        )
        delivered = [item for item in decisions if item.delivered]
        assert len(delivered) == 1


def test_save_decision_persists_why_now_for_suggested_actions():
    user = _ensure_user("why-now@example.com")
    signal = AttentionSignal(
        id="sig-why-1",
        category="calendar",
        priority=1,
        title="Kalender Erinnerung",
        message="Termin startet in 20 Minuten.",
        suggested_actions=[
            ActionSpecLite(
                domain="calendar",
                action="open_event",
                action_type="open_calendar_event",
                args={"event_id": "evt-xyz"},
                risk_tier=0,
            )
        ],
        expires_at=datetime(2026, 1, 1, 12, 45, 0),
        dedupe_key="calendar:evt-xyz:45",
    )
    with get_session() as session:
        record = save_decision(
            session,
            user_id=user.id,
            decision=DeliveryDecision(
                signal=signal,
                queued_for_quiet_hours=False,
                channel=models.AttentionChannel.HUD,
                delivered=True,
            ),
            now=datetime(2026, 1, 1, 12, 0, 0),
        )
        suggested = (record.payload_json or {}).get("suggested_actions") or []
        assert suggested
        assert isinstance(suggested[0].get("why_now"), str)
        assert suggested[0].get("why_now")


def test_day_flow_prioritizes_top_two_signals():
    user = _ensure_user("day-flow@example.com")
    now = datetime(2031, 1, 1, 9, 0, 0)
    with get_session() as session:
        session.query(models.WorldStateSnapshot).filter(models.WorldStateSnapshot.user_id == user.id).delete()
        session.add(
            models.WorldStateSnapshot(
                user_id=user.id,
                ts=now,
                next_events_json=[
                    {
                        "id": "evt-day",
                        "title": "Morning standup",
                        "start": "2031-01-01T09:20:00Z",
                        "end": "2031-01-01T09:40:00Z",
                    }
                ],
                active_tasks_json=[
                    {
                        "id": "task-overdue",
                        "title": "Budget review",
                        "status": "pending",
                        "due_at": "2031-01-01T08:40:00Z",
                    }
                ],
                comms_summary_json={"unread_important_emails": 0, "unread_total": 0},
                derived_risks_json=["home_security"],
            )
        )
    with get_session() as session:
        signals = collect_signals(session, user, now=now)
        policy = _policy(user.id)
        decisions = apply_decision_engine(session, user, policy, signals, now=now)
        delivered = [item for item in decisions if item.delivered]
        assert len(delivered) == 2
        action_types = [
            item.signal.suggested_actions[0].action_type
            for item in delivered
            if item.signal.suggested_actions
        ]
        assert "review_world_risk" in action_types
        assert "review_task_queue" in action_types
