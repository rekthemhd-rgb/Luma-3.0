from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import AttentionAckRequest, AttentionDecisionRead, NotificationPolicyRead, NotificationPolicyUpdate

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/attention", tags=["attention"])


def _get_or_create_policy(session: Session, user_id: int) -> models.NotificationPolicy:
    policy = (
        session.query(models.NotificationPolicy)
        .filter(models.NotificationPolicy.user_id == user_id)
        .first()
    )
    if policy:
        return policy
    policy = models.NotificationPolicy(user_id=user_id)
    session.add(policy)
    session.flush()
    return policy


def _policy_read(policy: models.NotificationPolicy) -> NotificationPolicyRead:
    return NotificationPolicyRead(
        id=policy.id,
        user_id=policy.user_id,
        focus_mode=policy.focus_mode,
        meeting_silence=policy.meeting_silence,
        night_silence=policy.night_silence,
        night_start_hour=policy.night_start_hour,
        night_end_hour=policy.night_end_hour,
        late_risk_threshold_minutes=policy.late_risk_threshold_minutes,
        overload_cooldown_minutes=policy.overload_cooldown_minutes,
        created_at=policy.created_at,
        updated_at=policy.updated_at,
    )


def _decision_read(decision: models.AttentionDecision) -> AttentionDecisionRead:
    return AttentionDecisionRead(
        id=decision.id,
        snapshot_id=decision.snapshot_id,
        decision_type=decision.decision_type.value,
        channel=decision.channel.value,
        message=decision.message,
        reason=decision.reason,
        urgency_score=decision.urgency_score,
        requires_ack=decision.requires_ack,
        status=decision.status.value,
        created_at=decision.created_at,
        acknowledged_at=decision.acknowledged_at,
    )


@router.get("/queue", response_model=list[AttentionDecisionRead])
def attention_queue(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    decisions = (
        session.query(models.AttentionDecision)
        .filter(
            models.AttentionDecision.user_id == user.id,
            models.AttentionDecision.status == models.AttentionDecisionStatus.PENDING,
        )
        .order_by(models.AttentionDecision.created_at.desc())
        .limit(100)
        .all()
    )
    return [_decision_read(decision) for decision in decisions]


@router.post("/ack", response_model=AttentionDecisionRead)
def ack_attention(
    payload: AttentionAckRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    decision = session.get(models.AttentionDecision, payload.decision_id)
    if not decision or decision.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Decision not found")
    decision.status = models.AttentionDecisionStatus.ACKED
    decision.acknowledged_at = datetime.utcnow()
    session.add(decision)
    return _decision_read(decision)


@router.patch("/policy", response_model=NotificationPolicyRead)
def update_policy(
    payload: NotificationPolicyUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = _get_or_create_policy(session, user.id)
    now = datetime.utcnow()
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(policy, key, value)
    policy.updated_at = now
    session.add(policy)
    return _policy_read(policy)
