import os

TEST_DB_PATH = os.path.abspath("./test_coach.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_coach.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models, user_model
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "coach@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "coach@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_coach_consent_flow():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "coach@example.com").first()
            user_model.record_signal(session, user.id, "rejected_draft", {"draft_id": "d1"})
            user_model.record_signal(session, user.id, "edited_draft", {"draft_id": "d2"})
            user_model.record_signal(session, user.id, "edited_draft", {"draft_id": "d3"})

        ask = client.post("/coach/ask", headers=headers)
        assert ask.status_code == 200
        session_id = ask.json()["session_id"]

        consent = client.post(
            "/coach/consent",
            headers=headers,
            json={"session_id": session_id, "consent": True},
        )
        assert consent.status_code == 200
        assert "Next step" in consent.json()["next_step"]

        history = client.get("/coach/history", headers=headers)
        assert history.status_code == 200
        assert any(item["id"] == session_id for item in history.json())


def test_coach_decline():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "coach@example.com").first()
            user_model.record_signal(session, user.id, "overtrade", {"max_trades_per_day": 5})

        ask = client.post("/coach/ask", headers=headers)
        session_id = ask.json()["session_id"]
        consent = client.post(
            "/coach/consent",
            headers=headers,
            json={"session_id": session_id, "consent": False},
        )
        assert consent.status_code == 200
        assert consent.json()["consent_status"] == "declined"

