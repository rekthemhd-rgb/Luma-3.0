import os

TEST_DB_PATH = os.path.abspath("./test_approvals.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_approvals.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session
from libs.core.executor import execute_plan


def _auth_headers(client: TestClient, email: str = "approvals@example.com") -> dict:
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


def _seed_gmail_context(user_email: str, draft_id: str) -> None:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == user_email).first()
        task = models.Task(name="draft-task", description="email", confirmed=True)
        session.add(task)
        session.flush()
        account = models.OAuthAccount(
            provider="google",
            user_id=user.id,
            account_email=user_email,
            access_token_enc="enc",
            refresh_token_enc=None,
            scopes=["gmail.send"],
            expires_at=None,
        )
        draft = models.EmailDraft(
            user_id=user.id,
            provider="google",
            external_id=draft_id,
            to=["user@example.com"],
            subject="Subject",
            task_id=task.id,
            status="draft",
            confirmation_hash="hash",
        )
        session.add(account)
        session.add(draft)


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
        assert payload["approval_tier"] in {"auto", "confirm", "2fa"}
        assert payload["risk_label"] in {"low", "medium", "high"}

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


def test_duplicate_approval_request_reuses_pending_request():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        body = {
            "action_type": "send_email",
            "action_payload_json": {"to": "user@example.com", "body": "secret"},
            "summary_md": "Send email",
        }
        first = client.post("/approvals/request", headers=headers, json=body)
        second = client.post("/approvals/request", headers=headers, json=body)
        assert first.status_code == 200
        assert second.status_code == 200
        assert first.json()["id"] == second.json()["id"]

        pending = client.get("/approvals/pending", headers=headers)
        assert pending.status_code == 200
        ids = [item["id"] for item in pending.json()]
        assert ids.count(first.json()["id"]) == 1


def test_send_email_approval_retries_then_succeeds(monkeypatch):
    email = "approvals-retry@example.com"
    draft_id = "draft-retry-1"
    with TestClient(app) as client:
        headers = _auth_headers(client, email=email)
        _seed_gmail_context(email, draft_id)

        monkeypatch.setenv("JARVIS_RETRY_ATTEMPTS", "3")
        monkeypatch.setenv("JARVIS_RETRY_BASE_SECONDS", "0")
        monkeypatch.setenv("JARVIS_RETRY_MAX_SECONDS", "0")
        monkeypatch.setattr("app.routers.approvals.google_oauth.ensure_google_access_token", lambda *args, **kwargs: "token")

        class FlakyClient:
            calls = 0

            def __init__(self, _token: str):
                pass

            def send_draft(self, _draft_id: str) -> None:
                FlakyClient.calls += 1
                if FlakyClient.calls < 3:
                    raise RuntimeError("transient_error")

        monkeypatch.setattr("app.routers.approvals.GmailClient", FlakyClient)

        create = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "send_email",
                "action_payload_json": {"draft_id": draft_id},
                "summary_md": "Send draft",
            },
        )
        assert create.status_code == 200
        approval_id = create.json()["id"]
        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert approve.status_code == 200
        assert approve.json()["status"] == models.ApprovalStatus.APPROVED.value
        assert FlakyClient.calls == 3


def test_send_email_approval_moves_to_dead_letter_after_retries(monkeypatch):
    email = "approvals-deadletter@example.com"
    draft_id = "draft-dead-1"
    with TestClient(app) as client:
        headers = _auth_headers(client, email=email)
        _seed_gmail_context(email, draft_id)

        monkeypatch.setenv("JARVIS_RETRY_ATTEMPTS", "2")
        monkeypatch.setenv("JARVIS_RETRY_BASE_SECONDS", "0")
        monkeypatch.setenv("JARVIS_RETRY_MAX_SECONDS", "0")
        monkeypatch.setattr("app.routers.approvals.google_oauth.ensure_google_access_token", lambda *args, **kwargs: "token")

        class BrokenClient:
            def __init__(self, _token: str):
                pass

            def send_draft(self, _draft_id: str) -> None:
                raise RuntimeError("provider_down")

        monkeypatch.setattr("app.routers.approvals.GmailClient", BrokenClient)

        create = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "send_email",
                "action_payload_json": {"draft_id": draft_id},
                "summary_md": "Send draft",
            },
        )
        assert create.status_code == 200
        approval_id = create.json()["id"]
        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert approve.status_code == 502

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        incident = (
            session.query(models.Incident)
            .filter(models.Incident.title == "dead_letter:send_email")
            .order_by(models.Incident.id.desc())
            .first()
        )
        assert incident is not None
        assert draft_id in (incident.description or "")
        audit = (
            session.query(models.AuditLog)
            .filter(models.AuditLog.actor_id == user.id, models.AuditLog.action.like("dead_letter:send_email:%"))
            .order_by(models.AuditLog.id.desc())
            .first()
        )
        assert audit is not None


def test_high_risk_approval_requires_2fa_code(monkeypatch):
    email = "approvals-2fa@example.com"
    with TestClient(app) as client:
        headers = _auth_headers(client, email=email)
        monkeypatch.setenv("JARVIS_APPROVAL_2FA_CODE", "777777")

        create = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "delete_data",
                "action_payload_json": {"kind": "memory_item", "memory_id": 999999},
                "summary_md": "Delete memory item",
            },
        )
        assert create.status_code == 200
        approval_id = create.json()["id"]

        blocked = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert blocked.status_code == 403

        approved = client.post(
            f"/approvals/{approval_id}/approve",
            headers=headers,
            json={"approval_code": "777777"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == models.ApprovalStatus.APPROVED.value

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        two_fa_fail = (
            session.query(models.AuditLog)
            .filter(
                models.AuditLog.actor_id == user.id,
                models.AuditLog.action.like("approval_2fa_failed:%"),
            )
            .order_by(models.AuditLog.id.desc())
            .first()
        )
        assert two_fa_fail is not None


def test_approval_execution_records_undo_hooks_for_reversible_actions():
    email = "approvals-undo@example.com"
    with TestClient(app) as client:
        headers = _auth_headers(client, email=email)

        memory_req = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "write_memory",
                "action_payload_json": {"content": "undo me"},
                "summary_md": "Write memory",
            },
        )
        followup_req = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "create_followup",
                "action_payload_json": {
                    "name": "Max",
                    "due_at": "2030-01-01T10:00:00",
                    "suggested_action": "Ping Max",
                },
                "summary_md": "Create follow-up",
            },
        )
        workstyle_req = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "update_work_style",
                "action_payload_json": {"updates": {"interruption_tolerance": "low"}},
                "summary_md": "Update work style",
            },
        )
        contact_req = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "update_contact_profile",
                "action_payload_json": {
                    "name": "Alice",
                    "relationship_type": "friend",
                    "communication_style": "loose",
                },
                "summary_md": "Update contact",
            },
        )
        for response in (memory_req, followup_req, workstyle_req, contact_req):
            assert response.status_code == 200

        for response in (memory_req, followup_req, workstyle_req, contact_req):
            approval_id = response.json()["id"]
            approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
            assert approve.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        undo_logs = (
            session.query(models.UndoLog)
            .filter(models.UndoLog.user_id == user.id)
            .order_by(models.UndoLog.id.asc())
            .all()
        )
        strategies = [item.undo_strategy for item in undo_logs]
        assert "delete_memory_item" in strategies
        assert "delete_followup" in strategies
        assert "restore_work_style" in strategies
        assert "restore_contact_profile" in strategies

