from __future__ import annotations

import os
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, proactive, google_oauth
from libs.core.google_calendar_client import GoogleCalendarClient
from libs.core.maps import get_maps_provider

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/planning", tags=["planning"])


@router.get("/today")
def today_timeline(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    account = (
        session.query(models.OAuthAccount)
        .filter(
            models.OAuthAccount.user_id == user.id,
            models.OAuthAccount.provider == "google",
        )
        .first()
    )
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Google connector not found")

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
    buffer_minutes = profile.buffer_minutes if profile else 10

    provider = None
    try:
        provider = get_maps_provider()
    except Exception:
        provider = None

    now = datetime.utcnow()
    end_of_day = datetime.utcnow().replace(hour=23, minute=59, second=59, microsecond=0)
    
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
    calendar = GoogleCalendarClient(access_token)
    events = calendar.list(now.isoformat() + "Z", end_of_day.isoformat() + "Z")
    origin = f"{location.latitude},{location.longitude}"
    plan = proactive.orchestrate_plan(
        events=events,
        provider=provider,
        origin=origin,
        mode=mode,
        buffer_minutes=buffer_minutes,
        now=now,
        checkpoints=[60, 30, 15],
    )
    timeline = []
    for entry in plan.events:
        payload = {
            "event_id": entry.event.id,
            "title": entry.event.title,
            "start": entry.event.start,
            "location": entry.event.location,
        }
        if entry.leave_alert:
            payload["leave_by_time"] = entry.leave_alert.leave_time.isoformat()
            payload["eta_minutes"] = entry.leave_alert.eta_minutes
            payload["late_risk"] = entry.leave_alert.late_risk
        if entry.question:
            payload["question"] = entry.question.text
            payload["remind_at"] = entry.question.remind_at.isoformat() if entry.question.remind_at else None
        timeline.append(payload)
    return {
        "events": timeline,
        "questions": [question.text for question in plan.questions],
        "adjustments": [adjustment.__dict__ for adjustment in plan.adjustments],
    }
