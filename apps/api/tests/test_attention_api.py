import os

TEST_DB_PATH = os.path.abspath("./test_attention_api.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_attention_api.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "attention@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "attention@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_decision(user_id: int, payload_json: dict | None = None) -> int:
    with get_session() as session:
        decision = models.AttentionDecision(
            user_id=user_id,
            decision_type=models.AttentionDecisionType.NOTIFY,
            channel=models.AttentionChannel.HUD,
            message="Check this update.",
            reason="late_risk",
            urgency_score=80,
            payload_json=payload_json or {},
            requires_ack=True,
            status=models.AttentionDecisionStatus.PENDING,
            created_at=datetime.utcnow(),
        )
        session.add(decision)
        session.flush()
        return decision.id


def test_attention_queue_and_ack():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "attention@example.com").first()
            decision_id = _create_decision(user.id)

        queue = client.get("/attention/queue", headers=headers)
        assert queue.status_code == 200
        assert any(item["id"] == decision_id for item in queue.json())

        ack = client.post("/attention/ack", headers=headers, json={"decision_id": decision_id})
        assert ack.status_code == 200
        assert ack.json()["status"] == "acked"


def test_attention_policy_patch():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        read = client.get("/attention/policy", headers=headers)
        assert read.status_code == 200
        assert read.json()["enabled"] is True
        response = client.patch(
            "/attention/policy",
            headers=headers,
            json={
                "focus_mode": True,
                "night_silence": False,
                "max_notifications_per_hour": 3,
                "minimum_priority_to_notify": 1,
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["focus_mode"] is True
        assert data["night_silence"] is False
        assert data["max_notifications_per_hour"] == 3
        assert data["minimum_priority_to_notify"] == 1


def test_attention_queue_includes_autonomy_execution_mode():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "attention@example.com").first()
            decision_id = _create_decision(
                user.id,
                payload_json={
                    "priority": 1,
                    "suggested_actions": [
                        {
                            "domain": "calendar",
                            "action": "open_event",
                            "action_type": "open_calendar_event",
                            "args": {"event_id": "evt-1"},
                            "risk_tier": 0,
                            "why_now": "Event starts soon.",
                        }
                    ],
                },
            )

        queue = client.get("/attention/queue", headers=headers)
        assert queue.status_code == 200
        item = next(entry for entry in queue.json() if entry["id"] == decision_id)
        action = item["actions"][0]
        assert action["type"] == "actionspec"
        assert action["action_type"] == "open_calendar_event"
        assert action["execution_mode"] in {"auto", "ask"}
        assert "needs_clarification" in action
        assert action["why_now"] == "Event starts soon."

