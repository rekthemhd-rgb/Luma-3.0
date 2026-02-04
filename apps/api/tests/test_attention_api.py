import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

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


def _create_decision(user_id: int) -> int:
    with get_session() as session:
        decision = models.AttentionDecision(
            user_id=user_id,
            decision_type=models.AttentionDecisionType.NOTIFY,
            channel=models.AttentionChannel.HUD,
            message="Check this update.",
            reason="late_risk",
            urgency_score=80,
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
        response = client.patch(
            "/attention/policy",
            headers=headers,
            json={"focus_mode": True, "night_silence": False},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["focus_mode"] is True
        assert data["night_silence"] is False
