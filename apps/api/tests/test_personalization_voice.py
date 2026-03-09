import os

TEST_DB_PATH = os.path.abspath("./test_personalization_voice.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_personalization_voice.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "voicegoal@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "voicegoal@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_voice_personalization_goal_creation():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        session = client.post("/sessions", headers=headers, json={"type": "voice"})
        assert session.status_code == 200
        session_id = session.json()["id"]

        response = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Jarvis, das war zu hart – künftig sachlicher bei Kunden.",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert "Verstanden" in body["text"]

        goals = client.get("/learning/goals", headers=headers)
        assert goals.status_code == 200
        data = goals.json()
        assert len(data) >= 2
        directions = {goal["direction"] for goal in data}
        assert "positive" in directions
        assert "negative" in directions

