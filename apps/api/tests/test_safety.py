import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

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
        status_resp = client.get("/safety/status")
        assert status_resp.status_code == 200

        toggle = client.post("/safety/kill_switch", headers=headers, json={"enabled": True})
        assert toggle.status_code == 200
        assert toggle.json()["kill_switch"] is True


def test_executor_aborts_when_kill_switch_enabled():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        client.post("/safety/kill_switch", headers=headers, json={"enabled": True})
        goal = client.post(
            "/goals",
            headers=headers,
            json={"goal_type": "daily_briefing", "payload": {}},
        )
        task_id = goal.json()["id"]
        result = execute_plan(task_id)
        assert result == "killed"
