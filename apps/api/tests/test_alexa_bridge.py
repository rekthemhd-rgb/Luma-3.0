import os
import uuid

TEST_DB_PATH = os.path.abspath("./test_alexa_bridge.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_alexa_bridge.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("ALEXA_SKILL_TOKEN", "test-token")

from fastapi.testclient import TestClient

from app.main import app
from app.routers import alexa as alexa_router
from libs.core import models


def _ensure_owner(client: TestClient, email: str) -> None:
    client.post(
        "/auth/register",
        json={"email": email, "password": "owner", "role": "OWNER"},
    )


def test_alexa_webhook_requires_token():
    with TestClient(app) as client:
        _ensure_owner(client, f"owner-{uuid.uuid4().hex[:8]}@example.com")
        response = client.post("/alexa/webhook", json={"utterance": "Offene Follow-ups?"})
        assert response.status_code == 401


def test_alexa_webhook_returns_response():
    owner_email = f"owner-{uuid.uuid4().hex[:8]}@example.com"

    def _skill_user(session):
        user = session.query(models.User).filter(models.User.email == owner_email).first()
        assert user is not None
        return user

    original = alexa_router._get_skill_user
    alexa_router._get_skill_user = _skill_user
    try:
        with TestClient(app) as client:
            _ensure_owner(client, owner_email)
            response = client.post(
                "/alexa/webhook",
                json={"utterance": "Offene Follow-ups?"},
                headers={"X-Alexa-Token": "test-token"},
            )
            assert response.status_code == 200
            assert response.json()["response_text"]
    finally:
        alexa_router._get_skill_user = original

