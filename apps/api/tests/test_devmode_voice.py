from __future__ import annotations

import base64
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_devmode.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from app.routers import devops as devops_router
from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.schemas import SafeApplyResponse, SafeApplyStep


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _create_owner(client: TestClient, email: str) -> str:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    return response.json()["access_token"]


def test_devmode_voice_flow_triggers_safe_apply(monkeypatch) -> None:
    _reset_db()
    client = TestClient(app)
    token = _create_owner(client, "devmode-owner@example.com")

    enable = client.post("/devmode/enable", headers={"Authorization": f"Bearer {token}"})
    assert enable.status_code == 200
    assert enable.json()["enabled"] is True

    response = client.post(
        "/assistant/command",
        headers={"Authorization": f"Bearer {token}"},
        json={"text": "Jarvis, implement: add export button", "channel": "voice", "push_to_talk": True},
    )
    assert response.status_code == 200
    assert "Approval ID" in response.json()["text"]

    with get_session() as session:
        improvement = session.query(models.ImprovementRequest).first()
        assert improvement is not None
        ticket = session.query(models.DevTicket).first()
        assert ticket is not None
        patch_set = session.query(models.PatchSet).first()
        assert patch_set is not None
        approval = session.query(models.ApprovalRequest).filter_by(action_type="devmode_apply_patch").first()
        assert approval is not None
        approval_id = approval.id

    called = {"count": 0}

    def _fake_apply(payload, session, user):
        called["count"] += 1
        return SafeApplyResponse(
            status="success",
            patch_id=payload.patch_id,
            backup_id="backup_test",
            rollback=False,
            test_output="",
            steps=[SafeApplyStep(name="backup", status="success")],
        )

    monkeypatch.setattr(devops_router, "apply_patch_safe", _fake_apply)

    approve = client.post(
        f"/approvals/{approval_id}/approve",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert approve.status_code == 200
    payload = approve.json()
    assert payload["action_payload_json"]["safe_apply"]["status"] == "success"
    assert called["count"] == 1

