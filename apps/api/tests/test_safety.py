import os

TEST_DB_PATH = os.path.abspath("./test_safety.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_safety.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core.executor import execute_plan


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "safety@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "safety@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_kill_switch_status_and_toggle():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        try:
            status_resp = client.get("/safety/status")
            assert status_resp.status_code == 200

            toggle = client.post("/safety/kill_switch", headers=headers, json={"enabled": True})
            assert toggle.status_code == 200
            assert toggle.json()["kill_switch"] is True
        finally:
            client.post("/safety/kill_switch", headers=headers, json={"enabled": False})


def test_executor_aborts_when_kill_switch_enabled():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        try:
            client.post("/safety/kill_switch", headers=headers, json={"enabled": True})
            goal = client.post(
                "/goals",
                headers=headers,
                json={"goal_type": "daily_briefing", "payload": {}},
            )
            task_id = goal.json()["id"]
            result = execute_plan(task_id)
            assert result == "killed"
        finally:
            client.post("/safety/kill_switch", headers=headers, json={"enabled": False})

