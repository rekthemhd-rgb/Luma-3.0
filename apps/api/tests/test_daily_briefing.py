import os
import uuid

TEST_DB_PATH = os.path.abspath("./test_daily_briefing.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_daily_briefing.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core.executor import execute_plan


def test_daily_briefing_end_to_end():
    with TestClient(app) as client:
        email = f"planner-{uuid.uuid4().hex[:10]}@example.com"
        register = client.post(
            "/auth/register",
            json={
                "email": email,
                "password": "secret",
                "role": "OWNER",
            },
        )
        assert register.status_code == 200

        login = client.post(
            "/auth/login",
            data={"username": email, "password": "secret"},
        )
        assert login.status_code == 200
        token = login.json()["access_token"]

        goal = client.post(
            "/goals",
            headers={"Authorization": f"Bearer {token}"},
            json={"goal_type": "daily_briefing", "payload": {"focus": "operations"}},
        )
        assert goal.status_code == 201
        task_id = goal.json()["id"]

        result = execute_plan(task_id)
        assert result == "ok"

        task = client.get(f"/tasks/{task_id}")
        assert task.status_code == 200
        report = task.json()["report_md"]
        assert "# Summary" in report
        assert "# Actions" in report
        assert "# Results" in report
        assert "# Recommendations" in report

