from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import UserLocationRead, UserLocationUpdate

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/location", tags=["location"])


@router.post("/update", response_model=UserLocationRead)
def update_location(
    payload: UserLocationUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.UserLocation)
        .filter(models.UserLocation.user_id == user.id)
        .first()
    )
    if record:
        record.latitude = payload.lat
        record.longitude = payload.lon
        record.accuracy_meters = payload.accuracy
        record.source = payload.source
        record.updated_at = datetime.utcnow()
    else:
        record = models.UserLocation(
            user_id=user.id,
            latitude=payload.lat,
            longitude=payload.lon,
            accuracy_meters=payload.accuracy,
            source=payload.source,
            updated_at=datetime.utcnow(),
        )
        session.add(record)
    session.flush()
    return UserLocationRead(
        lat=record.latitude,
        lon=record.longitude,
        accuracy=record.accuracy_meters,
        source=record.source,
        updated_at=record.updated_at,
    )


@router.get("/current", response_model=UserLocationRead | None)
def current_location(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.UserLocation)
        .filter(models.UserLocation.user_id == user.id)
        .first()
    )
    if not record:
        return None
    return UserLocationRead(
        lat=record.latitude,
        lon=record.longitude,
        accuracy=record.accuracy_meters,
        source=record.source,
        updated_at=record.updated_at,
    )
