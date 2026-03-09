import os

TEST_DB_PATH = os.path.abspath("./test_call_screening.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_call_screening.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient, email: str) -> tuple[dict, int]:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    me = client.get("/users/me", headers=headers)
    user_id = me.json()["id"]
    return headers, user_id


def test_incoming_call_blocked():
    with TestClient(app) as client:
        headers, user_id = _auth_headers(client, "call@example.com")
        policy = client.patch(
            "/calls/policy",
            headers=headers,
            json={"blocked_numbers": ["+15550001111"]},
        )
        assert policy.status_code == 200
        response = client.post(
            "/calls/webhook/incoming",
            json={"user_id": user_id, "from": "+15550001111", "to": "+15551230000"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["action"] == "blocked"


def test_incoming_call_schedule_policy_disabled():
    with TestClient(app) as client:
        headers, user_id = _auth_headers(client, "schedule@example.com")
        policy = client.patch(
            "/calls/policy",
            headers=headers,
            json={"unknown_action": "schedule", "scheduling_permission": False},
        )
        assert policy.status_code == 200
        response = client.post(
            "/calls/webhook/incoming",
            json={"user_id": user_id, "from": "+15550002222", "to": "+15551230000"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["action"] == "callback"


def test_call_resolve_creates_follow_up():
    with TestClient(app) as client:
        headers, user_id = _auth_headers(client, "followup@example.com")
        incoming = client.post(
            "/calls/webhook/incoming",
            json={"user_id": user_id, "from": "+15550003333", "to": "+15551230000"},
        )
        assert incoming.status_code == 200
        call_id = incoming.json()["call_id"]

        resolve = client.post(
            "/calls/webhook/resolve",
            json={
                "record_id": call_id,
                "action": "callback",
                "reason": "Caller requested a quick update",
                "follow_up_in_days": 2,
            },
        )
        assert resolve.status_code == 200
        followups = client.get("/follow-ups/open", headers=headers)
        assert followups.status_code == 200
        items = followups.json()
        assert items
        assert any("Call back" in item["suggested_action"] for item in items)

