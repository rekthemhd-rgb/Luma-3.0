import os

TEST_DB_PATH = os.path.abspath("./test_attention_engine.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_attention_engine.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from datetime import datetime, timedelta

from libs.core import models
from libs.core.attention_engine import AttentionEngine


def _snapshot_with_event(start: datetime, end: datetime, risks: list[str]) -> models.WorldStateSnapshot:
    return models.WorldStateSnapshot(
        user_id=1,
        ts=datetime.utcnow(),
        next_events_json=[
            {
                "id": "evt-1",
                "title": "Standup",
                "start": start.isoformat() + "Z",
                "end": end.isoformat() + "Z",
                "location": "HQ",
                "attendees": [],
            }
        ],
        derived_risks_json=risks,
    )


def test_attention_engine_late_risk_notifies():
    engine = AttentionEngine()
    start = datetime.utcnow() + timedelta(minutes=10)
    end = start + timedelta(minutes=30)
    snapshot = _snapshot_with_event(start, end, ["late_risk"])
    policy = models.NotificationPolicy(user_id=1, late_risk_threshold_minutes=15, night_silence=False)
    decision = engine.evaluate(snapshot, None, None, policy)[0]
    assert decision.decision_type == models.AttentionDecisionType.NOTIFY
    assert decision.reason == "late_risk"


def test_attention_engine_overload_asks():
    engine = AttentionEngine()
    start = datetime.utcnow() + timedelta(hours=1)
    end = start + timedelta(minutes=30)
    snapshot = _snapshot_with_event(start, end, ["overload_risk"])
    policy = models.NotificationPolicy(user_id=1, night_silence=False)
    decision = engine.evaluate(snapshot, None, None, policy)[0]
    assert decision.decision_type == models.AttentionDecisionType.ASK
    assert "overloaded" in decision.message.lower()


def test_attention_engine_focus_mode_silences_non_critical():
    engine = AttentionEngine()
    start = datetime.utcnow() + timedelta(hours=1)
    end = start + timedelta(minutes=30)
    snapshot = _snapshot_with_event(start, end, ["overload_risk"])
    policy = models.NotificationPolicy(user_id=1, focus_mode=True, night_silence=False)
    decision = engine.evaluate(snapshot, None, None, policy)[0]
    assert decision.decision_type == models.AttentionDecisionType.SILENT

