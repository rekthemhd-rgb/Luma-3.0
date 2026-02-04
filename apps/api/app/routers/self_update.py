from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, models, self_update
from libs.core.schemas import DeploymentAttemptRead, ReleaseDeployRequest, ReleaseRead

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/self-update", tags=["self-update"])


@router.get("/releases", response_model=list[ReleaseRead])
def list_releases(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    releases = self_update.list_releases(session)
    return [ReleaseRead.model_validate(item) for item in releases]


@router.post("/deploy", response_model=ReleaseRead)
def request_deploy(
    payload: ReleaseDeployRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    release = models.Release(
        version=payload.version,
        status=models.ReleaseStatus.PENDING,
        artifacts_json={"use_built_images_only": payload.use_built_images_only},
    )
    session.add(release)
    session.flush()
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="self_update_deploy",
        action_payload_json=approvals.redact_payload(
            {"release_id": release.id, "version": payload.version, "use_built_images_only": payload.use_built_images_only}
        ),
        summary_md=f"Deploy release `{payload.version}`",
    )
    session.add(approval)
    session.flush()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"approval_id": approval.id, "message": "Approval required to deploy"},
    )


@router.post("/rollback/{release_id}", response_model=DeploymentAttemptRead)
def request_rollback(
    release_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    release = session.get(models.Release, release_id)
    if not release:
        raise HTTPException(status_code=404, detail="Release not found")
    approval = models.ApprovalRequest(
        user_id=user.id,
        action_type="self_update_rollback",
        action_payload_json=approvals.redact_payload({"release_id": release.id}),
        summary_md=f"Rollback release `{release.version}`",
    )
    session.add(approval)
    session.flush()
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"approval_id": approval.id, "message": "Approval required to rollback"},
    )
