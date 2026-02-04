from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import SessionCreate, SessionRead

from ..deps import get_current_user, get_db
from ..event_bus import event_bus

router = APIRouter(prefix="/sessions", tags=["sessions"])


@router.post("", response_model=SessionRead)
def create_session(
    payload: SessionCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    started_at = payload.started_at or datetime.utcnow()
    record = models.VoiceSession(
        user_id=user.id,
        session_type=payload.type,
        started_at=started_at,
    )
    session.add(record)
    session.flush()
    if payload.type == "voice":
        event_bus.publish("voice_session_state", {"session_id": record.id, "state": "LISTENING"})
    return SessionRead.model_validate(record)


@router.get("/current", response_model=SessionRead | None)
def current_session(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.VoiceSession)
        .filter(models.VoiceSession.user_id == user.id)
        .order_by(models.VoiceSession.created_at.desc())
        .first()
    )
    if not record:
        return None
    return SessionRead.model_validate(record)
