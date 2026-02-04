import os

TEST_DB_PATH = os.path.abspath("./test_assistant_command.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_assistant_command.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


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


def test_assistant_command_german_night_mode_needs_confirmation():
    with TestClient(app) as client:
        headers = _auth_headers(client, "intent-de@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Atlas, aktiviere Nachtmodus"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "activate_scene"
        assert "Needs confirmation" in (body.get("report_md") or "")

        logs = client.get("/audit-logs", headers=headers)
        assert logs.status_code == 200
        assert any("intent_match" in log["action"] for log in logs.json())


def test_assistant_command_english_briefing():
    with TestClient(app) as client:
        headers = _auth_headers(client, "intent-en@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Atlas briefing please"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "daily_briefing"
