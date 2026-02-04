from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import MobilityProfileRead, MobilityProfileUpdate

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/mobility", tags=["mobility"])


@router.patch("/profile", response_model=MobilityProfileRead)
def update_mobility_profile(
    payload: MobilityProfileUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.MobilityProfile)
        .filter(models.MobilityProfile.user_id == user.id)
        .first()
    )
    if not record:
        record = models.MobilityProfile(
            user_id=user.id,
            default_mode=payload.default_mode or "walk",
            buffer_minutes=payload.buffer_minutes or 10,
            preferences_json=payload.preferences_json,
            updated_at=datetime.utcnow(),
        )
        session.add(record)
    else:
        if payload.default_mode is not None:
            record.default_mode = payload.default_mode
        if payload.buffer_minutes is not None:
            record.buffer_minutes = payload.buffer_minutes
        if payload.preferences_json is not None:
            record.preferences_json = payload.preferences_json
        record.updated_at = datetime.utcnow()
    session.flush()
    return MobilityProfileRead.model_validate(record)
