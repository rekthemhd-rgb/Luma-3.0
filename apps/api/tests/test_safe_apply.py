from __future__ import annotations

import base64
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_safe_apply.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from app.routers import devops as devops_router
from libs.core import dev_copilot, models
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _create_owner(client: TestClient, email: str) -> str:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    return response.json()["access_token"]


def _seed_patch(session) -> models.DevPatch:
    project = models.DevProject(
        name="Test Project",
        repo_url_or_path="/workspace/Jarvis-3.0",
        stack="python",
        goals=["test"],
        tasks=[],
    )
    session.add(project)
    session.flush()
    patch = models.DevPatch(
        project_id=project.id,
        files_json=["README.md"],
        diff="",
        status=models.DevPatchStatus.PENDING,
    )
    session.add(patch)
    session.flush()
    return patch


def test_safe_apply_success(monkeypatch) -> None:
    _reset_db()
    with get_session() as session:
        patch = _seed_patch(session)

    monkeypatch.setattr(devops_router, "_run_backup", lambda session, user_id: models.BackupSnapshot(
        user_id=user_id,
        backup_id="backup_test",
        path="/tmp/backup",
        metadata_json={},
    ))
    monkeypatch.setattr(devops_router, "_apply_patch_diff", lambda diff: None)
    monkeypatch.setattr(devops_router, "_restart_services", lambda: None)
    monkeypatch.setattr(devops_router, "_check_health", lambda: None)
    monkeypatch.setattr(
        dev_copilot,
        "run_command",
        lambda command: dev_copilot.CommandResult(command=command, stdout="ok", stderr="", exit_code=0),
    )

    client = TestClient(app)
    token = _create_owner(client, "owner@example.com")
    response = client.post(
        "/devops/apply_patch_safe",
        headers={"Authorization": f"Bearer {token}"},
        json={"patch_id": str(patch.id), "run_tests": True, "restart_services": False},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["backup_id"] == "backup_test"

    with get_session() as session:
        stored = session.get(models.DevPatch, patch.id)
        assert stored.status == models.DevPatchStatus.APPLIED
        logs = session.query(models.AuditLog).filter(models.AuditLog.path == "/devops/apply_patch_safe").all()
        assert any("safe_apply_backup_success" in log.action for log in logs)


def test_safe_apply_tests_fail_triggers_rollback(monkeypatch) -> None:
    _reset_db()
    with get_session() as session:
        patch = _seed_patch(session)

    monkeypatch.setattr(devops_router, "_run_backup", lambda session, user_id: models.BackupSnapshot(
        user_id=user_id,
        backup_id="backup_test",
        path="/tmp/backup",
        metadata_json={},
    ))
    monkeypatch.setattr(devops_router, "_apply_patch_diff", lambda diff: None)
    monkeypatch.setattr(devops_router, "_restart_services", lambda: None)
    monkeypatch.setattr(devops_router, "_check_health", lambda: None)
    monkeypatch.setattr(
        dev_copilot,
        "run_command",
        lambda command: dev_copilot.CommandResult(command=command, stdout="fail", stderr="boom", exit_code=1),
    )
    rollback_calls = {"count": 0}

    def _rollback(session, user_id, backup_id):
        rollback_calls["count"] += 1
        return True

    monkeypatch.setattr(devops_router, "_rollback", _rollback)

    client = TestClient(app)
    token = _create_owner(client, "owner2@example.com")
    response = client.post(
        "/devops/apply_patch_safe",
        headers={"Authorization": f"Bearer {token}"},
        json={"patch_id": str(patch.id), "run_tests": True, "restart_services": False},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "failed"
    assert payload["rollback"] is True
    assert rollback_calls["count"] == 1

