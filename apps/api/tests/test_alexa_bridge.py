import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")
os.environ.setdefault("ALEXA_SKILL_TOKEN", "test-token")

from fastapi.testclient import TestClient

from app.main import app


def _ensure_owner(client: TestClient) -> None:
    client.post(
        "/auth/register",
        json={"email": "owner@example.com", "password": "owner", "role": "OWNER"},
    )


def test_alexa_webhook_requires_token():
    with TestClient(app) as client:
        _ensure_owner(client)
        response = client.post("/alexa/webhook", json={"utterance": "Offene Follow-ups?"})
        assert response.status_code == 401


def test_alexa_webhook_returns_response():
    with TestClient(app) as client:
        _ensure_owner(client)
        response = client.post(
            "/alexa/webhook",
            json={"utterance": "Offene Follow-ups?"},
            headers={"X-Alexa-Token": "test-token"},
        )
        assert response.status_code == 200
        assert response.json()["response_text"]
