from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.maps import get_maps_provider
from libs.core.schemas import NavigationSessionRead, NavigationStartRequest

from ..deps import get_current_user, get_db
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/nav", tags=["navigation"])


def _get_maps_provider():
    return get_maps_provider()


@router.get("/current", response_model=NavigationSessionRead | None)
def current_navigation(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.NavigationSession)
        .filter(
            models.NavigationSession.user_id == user.id,
            models.NavigationSession.status == models.NavigationStatus.ACTIVE,
        )
        .order_by(models.NavigationSession.started_at.desc())
        .first()
    )
    if not record:
        return None
    return NavigationSessionRead.model_validate(record)


@router.post("/start", response_model=NavigationSessionRead)
def start_navigation(
    payload: NavigationStartRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    provider=Depends(_get_maps_provider),
):
    location = (
        session.query(models.UserLocation)
        .filter(models.UserLocation.user_id == user.id)
        .first()
    )
    if not location:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Location not set")
    profile = (
        session.query(models.MobilityProfile)
        .filter(models.MobilityProfile.user_id == user.id)
        .first()
    )
    mode = profile.default_mode if profile else "walk"
    origin = f"{location.latitude},{location.longitude}"
    now = datetime.utcnow()
    eta = provider.eta(origin, payload.destination, mode, now)
    route = provider.route(origin, payload.destination, mode)
    next_step = route.steps[0] if route.steps else None

    record = models.NavigationSession(
        user_id=user.id,
        destination=payload.destination,
        origin=origin,
        mode=mode,
        eta_minutes=eta.duration_minutes,
        next_step=next_step,
        status=models.NavigationStatus.ACTIVE,
        started_at=now,
        updated_at=now,
    )
    session.add(record)
    session.flush()

    create_hud_card(
        session,
        user.id,
        "navigation",
        {
            "destination": payload.destination,
            "eta_minutes": eta.duration_minutes,
            "next_step": next_step,
            "status": "active",
        },
        priority=80,
    )
    event_bus.publish("nav_update", {"status": "active", "destination": payload.destination})
    return NavigationSessionRead.model_validate(record)


@router.post("/stop", response_model=NavigationSessionRead | None)
def stop_navigation(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    record = (
        session.query(models.NavigationSession)
        .filter(
            models.NavigationSession.user_id == user.id,
            models.NavigationSession.status == models.NavigationStatus.ACTIVE,
        )
        .order_by(models.NavigationSession.started_at.desc())
        .first()
    )
    if not record:
        return None
    record.status = models.NavigationStatus.STOPPED
    record.updated_at = datetime.utcnow()
    session.add(record)
    event_bus.publish("nav_update", {"status": "stopped", "destination": record.destination})
    return NavigationSessionRead.model_validate(record)
