import os

TEST_DB_PATH = os.path.abspath("./test_e2e_goldens.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_e2e_goldens.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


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


def test_golden_high_risk_approval_lifecycle_with_compliance_audit(monkeypatch):
    email = "golden-approval@example.com"
    monkeypatch.setenv("JARVIS_APPROVAL_2FA_CODE", "777777")

    with TestClient(app) as client:
        headers = _auth_headers(client, email)

        create = client.post(
            "/approvals/request",
            headers=headers,
            json={
                "action_type": "delete_data",
                "action_payload_json": {"kind": "memory_item", "memory_id": 424242},
                "summary_md": "Delete memory item",
            },
        )
        assert create.status_code == 200
        created = create.json()
        approval_id = created["id"]

        golden_create = {
            "status": "pending",
            "action_type": "delete_data",
            "approval_tier": "2fa",
            "risk_label": "high",
            "rollback_hint": None,
        }
        for key, value in golden_create.items():
            assert created.get(key) == value

        blocked = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert blocked.status_code == 403

        approved = client.post(
            f"/approvals/{approval_id}/approve",
            headers=headers,
            json={"approval_code": "777777"},
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        logs = (
            session.query(models.AuditLog)
            .filter(
                models.AuditLog.actor_id == user.id,
                models.AuditLog.correlation_id == f"approval:{approval_id}",
            )
            .order_by(models.AuditLog.id.asc())
            .all()
        )

    lifecycle = [str(item.action or "").split(":", 1)[0] for item in logs]
    golden_lifecycle = [
        "approval_request_created",
        "approval_2fa_failed",
        "approval_approved",
        "approval_execution_succeeded",
    ]
    assert lifecycle == golden_lifecycle


def test_golden_implicit_uncertain_followup_requires_approval_then_executes(monkeypatch):
    email = "golden-implicit-followup@example.com"
    approval_id: int | None = None
    monkeypatch.setattr("app.routers.assistant_command._try_consume_profile_onboarding_answer", lambda *args, **kwargs: None)

    with TestClient(app) as client:
        headers = _auth_headers(client, email)

        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut, eventuell."},
        )
        assert response.status_code == 200
        body = response.json()
        report_md = str(body.get("report_md") or "")
        assert "pending approval" in report_md.lower()

        pending = client.get("/approvals/pending", headers=headers)
        assert pending.status_code == 200
        approvals = pending.json()
        assert approvals
        target = next((item for item in approvals if item.get("action_type") == "create_followup"), None)
        assert target is not None
        approval_id = int(target["id"])

        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert approve.status_code == 200
        approved = approve.json()
        assert approved.get("status") == "approved"

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        assert user is not None
        followup = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id)
            .order_by(models.FollowUp.id.desc())
            .first()
        )
        assert followup is not None
        assert "anna" in str(followup.suggested_action or "").lower()

        logs = (
            session.query(models.AuditLog)
            .filter(
                models.AuditLog.actor_id == user.id,
                models.AuditLog.correlation_id == f"approval:{int(approval_id or 0)}",
            )
            .order_by(models.AuditLog.id.asc())
            .all()
        )

        lifecycle = [str(item.action or "").split(":", 1)[0] for item in logs]
        golden_lifecycle = [
            "approval_approved",
            "approval_execution_succeeded",
        ]
        assert lifecycle == golden_lifecycle

        request_log = (
            session.query(models.AuditLog)
            .filter(
                models.AuditLog.actor_id == user.id,
                models.AuditLog.action.like("approval_request:create_followup:%"),
            )
            .order_by(models.AuditLog.id.desc())
            .first()
        )
        assert request_log is not None
