import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_truth_gate.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_truth_gate.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_voice_session(client: TestClient, headers: dict) -> int:
    response = client.post("/sessions", headers=headers, json={"type": "voice"})
    assert response.status_code == 200
    return response.json()["id"]


def _seed_uncomfortable_feedback(email: str) -> None:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        session.add(
            models.FollowUp(
                user_id=user.id,
                source="test",
                due_at=datetime.utcnow() - timedelta(days=1),
                suggested_action="Send overdue follow-up",
                status=models.FollowUpStatus.OPEN,
                created_at=datetime.utcnow() - timedelta(days=2),
                updated_at=datetime.utcnow(),
            )
        )


def test_truth_gate_prompts_and_delivers_on_consent():
    with TestClient(app) as client:
        email = "truth@example.com"
        headers = _auth_headers(client, email)
        session_id = _create_voice_session(client, headers)
        _seed_uncomfortable_feedback(email)
        prompt = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "weekly reflection",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert prompt.status_code == 200
        assert "direct truth" in prompt.json()["text"].lower()
        consent = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Ja, sag's.",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert consent.status_code == 200
        assert "Missed deadlines" in consent.json()["text"]


def test_truth_gate_updates_preference_on_importance():
    with TestClient(app) as client:
        email = "truth-pref@example.com"
        headers = _auth_headers(client, email)
        session_id = _create_voice_session(client, headers)
        _seed_uncomfortable_feedback(email)
        client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "weekly reflection",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Nur wenn es wichtig ist.",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            preference = (
                session.query(models.TruthConsentPreference)
                .filter(models.TruthConsentPreference.user_id == user.id)
                .first()
            )
            assert preference.mode == models.TruthConsentMode.ASK_IF_SEVERE

