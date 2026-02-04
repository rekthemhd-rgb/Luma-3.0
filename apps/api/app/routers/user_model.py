from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, user_model
from libs.core.schemas import (
    ApprovalRequestRead,
    UserModelApplyRequest,
    UserModelProposalRead,
    UserModelRead,
    UserModelResponse,
    UserSignalRead,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/user_model", tags=["user_model"])


def _proposal_read(proposal: models.UserModelProposal) -> UserModelProposalRead:
    return UserModelProposalRead(
        id=proposal.id,
        proposal_key=proposal.proposal_key,
        proposed_changes=proposal.proposed_changes_json or {},
        reason=proposal.reason,
        status=proposal.status.value,
        created_at=proposal.created_at,
        updated_at=proposal.updated_at,
        applied_at=proposal.applied_at,
    )


def _model_read(model: models.UserModel) -> UserModelRead:
    return UserModelRead(
        id=model.id,
        user_id=model.user_id,
        decision_style=model.decision_style,
        risk_tolerance=model.risk_tolerance,
        interruption_tolerance=model.interruption_tolerance,
        procrastination_patterns=model.procrastination_patterns_json or [],
        communication_style_defaults=model.communication_style_defaults_json or {},
        reliability_metrics=model.reliability_metrics_json or {},
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


@router.get("", response_model=UserModelResponse)
def get_user_model(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    model = user_model.get_or_create_user_model(session, user.id)
    proposals = (
        session.query(models.UserModelProposal)
        .filter(
            models.UserModelProposal.user_id == user.id,
            models.UserModelProposal.status == models.UserModelProposalStatus.PENDING,
        )
        .order_by(models.UserModelProposal.created_at.desc())
        .all()
    )
    return UserModelResponse(
        model=_model_read(model),
        proposals=[_proposal_read(item) for item in proposals],
    )


@router.get("/signals", response_model=list[UserSignalRead])
def list_signals(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    signals = (
        session.query(models.UserSignal)
        .filter(models.UserSignal.user_id == user.id)
        .order_by(models.UserSignal.created_at.desc())
        .limit(200)
        .all()
    )
    return [
        UserSignalRead(
            id=signal.id,
            event_type=signal.event_type,
            payload=signal.payload_json or {},
            created_at=signal.created_at,
        )
        for signal in signals
    ]


@router.post("/apply_proposal", response_model=ApprovalRequestRead)
def apply_proposal(
    payload: UserModelApplyRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    proposal = session.get(models.UserModelProposal, payload.proposal_id)
    if not proposal or proposal.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    if proposal.status != models.UserModelProposalStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Proposal is not pending")

    existing = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.action_type == "apply_user_model",
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .all()
    )
    for request in existing:
        payload_data = request.action_payload_json or {}
        if payload_data.get("proposal_id") == proposal.id:
            return ApprovalRequestRead.model_validate(request)

    approval = models.ApprovalRequest(
        user_id=user.id,
        task_id=None,
        step_index=None,
        action_type="apply_user_model",
        action_payload_json={"proposal_id": proposal.id},
        summary_md=f"Apply user model proposal ({proposal.proposal_key})",
        status=models.ApprovalStatus.PENDING,
        expires_at=datetime.utcnow() + timedelta(hours=6),
    )
    session.add(approval)
    session.flush()
    return ApprovalRequestRead.model_validate(approval)
