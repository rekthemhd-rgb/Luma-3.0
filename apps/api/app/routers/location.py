from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import UserLocationRead, UserLocationUpdate

from ..deps import get_current_user, get_db, require_device_scopes

router = APIRouter(prefix="/location", tags=["location"])


@router.post("/update", response_model=UserLocationRead)
def update_location(
    payload: UserLocationUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return _upsert_location(payload, session, user)


@router.post("/device/update", response_model=UserLocationRead)
def update_location_device(
    payload: UserLocationUpdate,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("location:write")),
):
    user = _resolve_device_user(session, device_token)
    return _upsert_location(payload, session, user)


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


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user


def _upsert_location(
    payload: UserLocationUpdate,
    session: Session,
    user: models.User,
) -> UserLocationRead:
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
