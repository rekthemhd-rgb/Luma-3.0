import os

TEST_DB_PATH = os.path.abspath("./test_misunderstanding.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_misunderstanding.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "clarify@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "clarify@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_low_confidence_intent_requires_clarification():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Jarvis, vormittags keine Meetings oder nachmittags?"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["confirmed"] is False
        assert "Clarification required" in (body.get("report_md") or "")

