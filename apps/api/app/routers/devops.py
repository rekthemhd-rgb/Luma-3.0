from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, backup_orchestrator, dev_copilot, models
from libs.core.schemas import SafeApplyRequest, SafeApplyResponse, SafeApplyStep

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/devops", tags=["devops"])


@dataclass
class ApplyTarget:
    diff: str
    patch: models.DevPatch | models.PatchSet
    kind: str


@router.post("/apply_patch_safe", response_model=SafeApplyResponse)
def apply_patch_safe(
    payload: SafeApplyRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    devmode = os.getenv("JARVIS_DISABLE_CELERY", "").lower() == "true"
    if not devmode:
        approval = autonomy.ensure_approved_or_request(
            session,
            user.id,
            "devops_apply_patch_safe",
            payload.model_dump(),
            summary_md=f"Apply patch safely: {payload.patch_id}",
        )
        if approval:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"approval_id": approval.id, "message": "Approval required to apply patch"},
            )
    steps: list[SafeApplyStep] = []
    backup_id: str | None = None
    rollback = False
    test_output: str | None = None

    def record_step(name: str, status_label: str, detail: str | None = None) -> None:
        steps.append(SafeApplyStep(name=name, status=status_label, detail=detail))
        session.add(
            models.AuditLog(
                actor_id=user.id,
                action=f"safe_apply_{name}_{status_label}",
                path="/devops/apply_patch_safe",
                method="POST",
            )
        )
        session.flush()

    def fail_response(message: str) -> SafeApplyResponse:
        return SafeApplyResponse(
            status="failed",
            patch_id=payload.patch_id,
            backup_id=backup_id,
            rollback=rollback,
            test_output=test_output,
            error=message,
            steps=steps,
        )

    try:
        snapshot = _run_backup(session, user.id)
        backup_id = snapshot.backup_id
        record_step("backup", "success", f"backup_id={backup_id}")
    except Exception as exc:
        record_step("backup", "failed", str(exc))
        return fail_response("Backup failed")

    try:
        target = _resolve_patch_target(session, payload.patch_id)
        _apply_patch_diff(target.diff)
        _mark_patch_applied(session, target)
        record_step("apply", "success", f"{target.kind}:{target.patch.id}")
    except Exception as exc:
        record_step("apply", "failed", str(exc))
        return fail_response("Patch apply failed")

    if payload.run_tests:
        test_command = _build_test_command(payload.test_selector)
        result = dev_copilot.run_command(test_command)
        test_output = _summarize_test_output(result)
        if result.exit_code != 0:
            record_step("tests", "failed", f"exit_code={result.exit_code}")
            rollback = _rollback(session, user.id, backup_id)
            record_step("rollback", "success" if rollback else "failed", "tests_failed")
            return fail_response("Tests failed")
        record_step("tests", "success", f"exit_code={result.exit_code}")

    if payload.restart_services:
        try:
            _restart_services()
            record_step("restart", "success")
        except Exception as exc:
            record_step("restart", "failed", str(exc))
            rollback = _rollback(session, user.id, backup_id)
            record_step("rollback", "success" if rollback else "failed", "restart_failed")
            return fail_response("Service restart failed")

    try:
        _check_health()
        record_step("healthcheck", "success")
    except Exception as exc:
        record_step("healthcheck", "failed", str(exc))
        rollback = _rollback(session, user.id, backup_id)
        record_step("rollback", "success" if rollback else "failed", "healthcheck_failed")
        return fail_response("Healthcheck failed")

    return SafeApplyResponse(
        status="success",
        patch_id=payload.patch_id,
        backup_id=backup_id,
        rollback=False,
        test_output=test_output,
        steps=steps,
    )


def _run_backup(session: Session, user_id: int) -> models.BackupSnapshot:
    return backup_orchestrator.run_backup(session, user_id)


def _resolve_patch_target(session: Session, patch_id: str) -> ApplyTarget:
    if patch_id.startswith("patchset:"):
        patch_set_id = int(patch_id.split(":", 1)[1])
        patch_set = session.get(models.PatchSet, patch_set_id)
        if not patch_set:
            raise HTTPException(status_code=404, detail="Patch set not found")
        return ApplyTarget(diff=patch_set.diff, patch=patch_set, kind="patchset")
    if patch_id.startswith("dev:"):
        dev_id = int(patch_id.split(":", 1)[1])
        patch = session.get(models.DevPatch, dev_id)
        if not patch:
            raise HTTPException(status_code=404, detail="Dev patch not found")
        return ApplyTarget(diff=patch.diff, patch=patch, kind="dev")

    if patch_id.isdigit():
        patch = session.get(models.DevPatch, int(patch_id))
        if patch:
            return ApplyTarget(diff=patch.diff, patch=patch, kind="dev")
        patch_set = session.get(models.PatchSet, int(patch_id))
        if patch_set:
            return ApplyTarget(diff=patch_set.diff, patch=patch_set, kind="patchset")
    raise HTTPException(status_code=404, detail="Patch not found")


def _apply_patch_diff(diff: str) -> None:
    repo_path = os.getenv("SAFE_APPLY_REPO_PATH", os.getcwd())
    process = subprocess.run(
        ["git", "apply", "-"],
        input=diff,
        text=True,
        capture_output=True,
        cwd=repo_path,
    )
    if process.returncode != 0:
        raise RuntimeError(process.stderr.strip() or "git apply failed")


def _mark_patch_applied(session: Session, target: ApplyTarget) -> None:
    if isinstance(target.patch, models.DevPatch):
        target.patch.status = models.DevPatchStatus.APPLIED
    else:
        target.patch.status = models.PatchSetStatus.APPLIED
    session.add(target.patch)
    session.flush()


def _build_test_command(test_selector: str | None) -> str:
    return f"pytest {test_selector}".strip()


def _summarize_test_output(result: dev_copilot.CommandResult) -> str:
    combined = "\n".join([result.stdout.strip(), result.stderr.strip()]).strip()
    return combined[-4000:] if combined else ""


def _restart_services() -> None:
    command = os.getenv("SAFE_APPLY_RESTART_COMMAND", "docker compose restart").strip()
    if not command:
        return
    process = subprocess.run(command, shell=True, capture_output=True, text=True)
    if process.returncode != 0:
        raise RuntimeError(process.stderr.strip() or "Restart command failed")


def _check_health() -> None:
    base_url = os.getenv("SAFE_APPLY_HEALTH_URL", "http://localhost:8000").rstrip("/")
    for path in ("/healthz", "/readyz"):
        response = httpx.get(f"{base_url}{path}", timeout=10)
        if response.status_code != status.HTTP_200_OK:
            raise RuntimeError(f"Healthcheck failed: {path} -> {response.status_code}")


def _rollback(session: Session, user_id: int, backup_id: str | None) -> bool:
    if not backup_id:
        return False
    try:
        backup_orchestrator.restore_backup(session, user_id, backup_id)
        return True
    except Exception:
        return False
