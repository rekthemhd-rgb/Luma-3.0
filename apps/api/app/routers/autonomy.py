from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, learning, models
from libs.core.schemas import (
    AutonomyDecisionEvaluateRequest,
    AutonomyFeedbackRequest,
    AutonomyFeedbackResponse,
    AutonomyDecisionRead,
    AutonomySettingsRead,
    AutonomySettingsUpdate,
    UndoActionResponse,
)

from ..deps import get_db, require_roles

router = APIRouter(prefix="/autonomy", tags=["autonomy"])


@router.get("/settings", response_model=AutonomySettingsRead)
def get_autonomy_settings(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    settings = autonomy.get_autonomy_settings(session)
    return AutonomySettingsRead(
        autonomy_level=settings.autonomy_level.value,
        allowed_low_risk_actions=settings.allowed_low_risk_actions,
        quiet_hours=settings.quiet_hours,
        action_policies=settings.action_policies,
        confidence_thresholds=settings.confidence_thresholds,
    )


@router.patch("/settings", response_model=AutonomySettingsRead)
def update_autonomy_settings(
    payload: AutonomySettingsUpdate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    settings = autonomy.update_autonomy_settings(session, payload.model_dump(exclude_unset=True))
    return AutonomySettingsRead(
        autonomy_level=settings.autonomy_level.value,
        allowed_low_risk_actions=settings.allowed_low_risk_actions,
        quiet_hours=settings.quiet_hours,
        action_policies=settings.action_policies,
        confidence_thresholds=settings.confidence_thresholds,
    )


@router.post("/undo", response_model=UndoActionResponse, status_code=status.HTTP_200_OK)
def undo_last_action(
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    record = autonomy.undo_last_action(session, user.id)
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No undoable action found")
    return UndoActionResponse(status=record.status.value, action_type=record.action_type, undo_id=record.id)


@router.post("/evaluate", response_model=AutonomyDecisionRead)
def evaluate_autonomy_action(
    payload: AutonomyDecisionEvaluateRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    decision = autonomy.evaluate_action(
        session,
        action_type=payload.action_type,
        payload=payload.payload,
        confidence=payload.confidence,
        requires_confirmation=payload.requires_confirmation,
        user_id=user.id,
    )
    return AutonomyDecisionRead(
        allowed=decision.allowed,
        requires_approval=decision.requires_approval,
        risk=decision.risk.value,
        reason=decision.reason,
        needs_clarification=decision.needs_clarification,
        clarification_question=decision.clarification_question,
        confidence_input=decision.confidence_input,
        confidence_effective=decision.confidence_effective,
        confidence_bias=decision.confidence_bias,
        preference_bias=decision.preference_bias,
        bias_breakdown=decision.bias_breakdown or {},
    )


@router.post("/feedback", response_model=AutonomyFeedbackResponse)
def record_autonomy_feedback(
    payload: AutonomyFeedbackRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    outcome = str(payload.outcome or "").strip().lower()
    if outcome not in {"approved", "rejected"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid outcome")
    learning.record_approval_feedback(session, user.id, payload.action_type, outcome)
    return AutonomyFeedbackResponse(status="recorded", action_type=payload.action_type, outcome=outcome)
