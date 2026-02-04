import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core.executor import execute_plan


def test_daily_briefing_end_to_end():
    with TestClient(app) as client:
        register = client.post(
            "/auth/register",
            json={
                "email": "planner@example.com",
                "password": "secret",
                "role": "OWNER",
            },
        )
        assert register.status_code in (200, 201)

        login = client.post(
            "/auth/login",
            data={"username": "planner@example.com", "password": "secret"},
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
