import os

TEST_DB_PATH = os.path.abspath("./test_user_model.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_user_model.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models, user_model
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "model@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "model@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_user_model_and_signals():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "model@example.com").first()
            user_model.record_signal(session, user.id, "overtrade", {"max_trades_per_day": 5})

        response = client.get("/user_model", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["model"]["risk_tolerance"] in {"low", "med", "high"}

        signals = client.get("/user_model/signals", headers=headers)
        assert signals.status_code == 200
        assert any(signal["event_type"] == "overtrade" for signal in signals.json())


def test_user_model_apply_proposal_creates_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "model@example.com").first()
            proposal = user_model._create_proposal(
                session,
                user.id,
                "risk_tolerance",
                {"risk_tolerance": "low"},
                reason="overtrade_detected",
            )
            proposal_id = proposal.id

        response = client.post(
            "/user_model/apply_proposal",
            headers=headers,
            json={"proposal_id": proposal_id},
        )
        assert response.status_code == 200
        assert response.json()["action_type"] == "apply_user_model"

