import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session
from libs.core.executor import execute_plan


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "approvals@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "approvals@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_approval_request_api_flow():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        create = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "send_email",
                "action_payload_json": {"to": "user@example.com", "body": "secret"},
                "summary_md": "Send email",
            },
        )
        assert create.status_code == 200
        payload = create.json()
        assert payload["action_payload_json"]["body"] == "[redacted]"

        pending = client.get("/approvals/pending", headers=headers)
        assert pending.status_code == 200
        assert pending.json()

        approve = client.post(f"/approvals/{payload['id']}/approve", headers=headers)
        assert approve.status_code == 200
        assert approve.json()["status"] == models.ApprovalStatus.APPROVED.value


def test_executor_creates_approval_for_external_action():
    with TestClient(app) as client:
        _auth_headers(client)
    with get_session() as session:
        task = models.Task(
            name="email",
            description="Send email",
            goal_type="assistant_command",
            goal_payload={},
            plan_json={
                "steps": [
                    {
                        "name": "send email",
                        "action": "send_email",
                        "params": {"to": "user@example.com", "body": "secret"},
                    }
                ]
            },
            confirmed=False,
        )
        session.add(task)
        session.flush()
        task_id = task.id

    result = execute_plan(task_id)
    assert result == "awaiting_approval"

    with get_session() as session:
        approval = (
            session.query(models.ApprovalRequest)
            .filter(models.ApprovalRequest.task_id == task_id)
            .first()
        )
        assert approval is not None
        run = (
            session.query(models.TaskRun)
            .filter(models.TaskRun.task_id == task_id)
            .order_by(models.TaskRun.id.desc())
            .first()
        )
        assert run.status == models.TaskStatus.AWAITING_APPROVAL
