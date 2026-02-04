from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import coaching, models
from libs.core.schemas import CoachingAskResponse, CoachingConsentRequest, CoachingHistoryRead

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/coach", tags=["coach"])


def _history_read(session: models.CoachingSession) -> CoachingHistoryRead:
    return CoachingHistoryRead(
        id=session.id,
        category=session.category.value,
        question=session.question,
        consent_status=session.consent_status.value,
        response_message=session.response_message,
        next_step=session.next_step,
        evidence=session.evidence_json or [],
        created_at=session.created_at,
        responded_at=session.responded_at,
    )


@router.post("/ask", response_model=CoachingAskResponse)
def ask_coaching(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    existing = (
        session.query(models.CoachingSession)
        .filter(
            models.CoachingSession.user_id == user.id,
            models.CoachingSession.consent_status == models.CoachingConsentStatus.PENDING,
        )
        .order_by(models.CoachingSession.created_at.desc())
        .first()
    )
    if existing:
        return CoachingAskResponse(
            session_id=existing.id,
            category=existing.category.value,
            question=existing.question,
            evidence=existing.evidence_json or [],
        )

    moment = coaching.detect_coaching_moment(session, user.id)
    if not moment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No coaching moment")

    record = models.CoachingSession(
        user_id=user.id,
        category=models.CoachingCategory(moment["category"]),
        question=coaching.COACHING_QUESTION,
        evidence_json=moment["evidence"],
        consent_status=models.CoachingConsentStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(record)
    session.flush()
    return CoachingAskResponse(
        session_id=record.id,
        category=record.category.value,
        question=record.question,
        evidence=record.evidence_json or [],
    )


@router.post("/consent", response_model=CoachingHistoryRead)
def coach_consent(
    payload: CoachingConsentRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = session.get(models.CoachingSession, payload.session_id)
    if not record or record.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Coaching session not found")
    if record.consent_status != models.CoachingConsentStatus.PENDING:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Coaching session already resolved")

    if payload.consent:
        message, next_step = coaching.build_feedback(record.category.value, record.evidence_json or [])
        record.consent_status = models.CoachingConsentStatus.ACCEPTED
        record.response_message = message
        record.next_step = next_step
    else:
        record.consent_status = models.CoachingConsentStatus.DECLINED
        record.response_message = coaching.build_neutral_summary(record.category.value, record.evidence_json or [])
        record.next_step = None
    record.responded_at = datetime.utcnow()
    session.add(record)
    return _history_read(record)


@router.get("/history", response_model=list[CoachingHistoryRead])
def coaching_history(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    records = (
        session.query(models.CoachingSession)
        .filter(models.CoachingSession.user_id == user.id)
        .order_by(models.CoachingSession.created_at.desc())
        .limit(200)
        .all()
    )
    return [_history_read(item) for item in records]
