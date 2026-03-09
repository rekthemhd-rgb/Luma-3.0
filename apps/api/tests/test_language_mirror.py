import os

TEST_DB_PATH = os.path.abspath("./test_language_mirror.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_language_mirror.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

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


def _create_session(client: TestClient, headers: dict) -> int:
    session = client.post("/sessions", headers=headers, json={"type": "voice"})
    assert session.status_code == 200
    return session.json()["id"]


def test_language_mirror_german():
    with TestClient(app) as client:
        headers = _auth_headers(client, "lang-de@example.com")
        session_id = _create_session(client, headers)
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Offene Follow-ups?",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["language"] == "de"
        assert "Keine offenen Follow-ups" in body["text"]

        session_res = client.get("/sessions/current", headers=headers)
        assert session_res.status_code == 200
        assert session_res.json()["language"] == "de"


def test_language_mirror_english():
    with TestClient(app) as client:
        headers = _auth_headers(client, "lang-en@example.com")
        session_id = _create_session(client, headers)
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Open follow-ups?",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["language"] == "en"
        assert "No open follow-ups" in body["text"]

