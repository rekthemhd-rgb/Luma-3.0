from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, backup_orchestrator, models
from libs.core.schemas import BackupSnapshotRead

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/backup", tags=["backup"])


@router.post("/run")
def run_backup(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="backup_run",
        action_payload_json=approvals.redact_payload({"action": "backup_run"}),
        summary_md="Run system backup",
    )
    session.add(approval)
    session.flush()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"approval_id": approval.id, "message": "Approval required to run backup"},
    )


@router.get("/list", response_model=list[BackupSnapshotRead])
def list_backups(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    snapshots = backup_orchestrator.list_backups(session, user.id)
    return [BackupSnapshotRead.model_validate(item) for item in snapshots]


@router.post("/restore/{backup_id}")
def restore_backup(
    backup_id: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="backup_restore",
        action_payload_json=approvals.redact_payload({"backup_id": backup_id}),
        summary_md=f"Restore backup `{backup_id}`",
    )
    session.add(approval)
    session.flush()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"approval_id": approval.id, "message": "Approval required to restore backup"},
    )
