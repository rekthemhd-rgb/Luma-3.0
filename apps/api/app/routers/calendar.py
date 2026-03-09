from __future__ import annotations

import os
import hashlib
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import learning, models, style, user_model, google_oauth
from libs.core.workstyle import get_or_create_work_style
from libs.core.calendar_tools import CalendarTool
from libs.core.crypto import decrypt
from libs.core.google_calendar_client import GoogleCalendarClient
from libs.core.scheduling import calculate_free_slots, propose_time_options
from libs.core.schemas import (
    CalendarEventCreate,
    CalendarEventRead,
    CalendarEventUpdate,
    CalendarFreeResponse,
    CalendarProposeRequest,
    CalendarProposeResponse,
    TonePreviewResponse,
)

from ..contact_intelligence import upsert_contacts_from_attendees
from ..deps import get_current_user, get_current_user_optional, get_db, require_roles

router = APIRouter(prefix="/calendar", tags=["calendar"])


def get_calendar_client_for_user(session: Session, user: models.User) -> CalendarTool:
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .first()
    )
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Google connector not found")
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
    access_token = google_oauth.ensure_google_access_token(session, account, client_id, client_secret)
    return GoogleCalendarClient(access_token)


def get_calendar_client(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
) -> CalendarTool:
    return get_calendar_client_for_user(session, user)


def get_calendar_client_optional(
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
) -> CalendarTool | None:
    if not user:
        return None
    try:
        return get_calendar_client_for_user(session, user)
    except HTTPException:
        return None
    except Exception:
        return None


@router.get("/events", response_model=list[CalendarEventRead])
def list_events(
    time_from: str = Query(..., alias="from"),
    time_to: str = Query(..., alias="to"),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CalendarTool = Depends(get_calendar_client),
):
    events = tool.list(time_from, time_to)
    for event in events:
        upsert_contacts_from_attendees(session, user, event.attendees)
    return [CalendarEventRead(**event.__dict__) for event in events]


@router.get("/free", response_model=CalendarFreeResponse)
def find_free(
    duration: int,
    time_from: str = Query(..., alias="from"),
    time_to: str = Query(..., alias="to"),
    tool: CalendarTool = Depends(get_calendar_client),
):
    events = tool.list(time_from, time_to)
    slots = calculate_free_slots(events, duration, time_from, time_to)
    return CalendarFreeResponse(slots=slots)


@router.post("/propose_times", response_model=CalendarProposeResponse)
def propose_times(
    payload: CalendarProposeRequest,
    tool: CalendarTool = Depends(get_calendar_client),
):
    events = tool.list(payload.time_from, payload.time_to)
    options = propose_time_options(
        events,
        payload.duration_minutes,
        payload.time_from,
        payload.time_to,
        payload.preference,
        payload.max_options,
    )
    return CalendarProposeResponse(
        options=[option.__dict__ for option in options],
        preference=payload.preference,
    )


@router.post("/events", response_model=CalendarEventRead)
def create_event(
    payload: CalendarEventCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CalendarTool = Depends(get_calendar_client),
):
    event = tool.create_event(payload.title, payload.start, payload.end, payload.location, payload.attendees)
    upsert_contacts_from_attendees(session, user, payload.attendees)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"calendar_create:{event.id}",
            path="/calendar/events",
            method="POST",
        )
    )
    return CalendarEventRead(**event.__dict__)


@router.patch("/events/{event_id}", response_model=CalendarEventRead)
def update_event(
    event_id: str,
    payload: CalendarEventUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
    tool: CalendarTool = Depends(get_calendar_client),
):
    if not payload.confirmation_token:
        token = secrets.token_urlsafe(16)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        record = models.CalendarUpdateToken(
            user_id=user.id,
            event_id=event_id,
            changes=payload.changes,
            confirmation_hash=token_hash,
        )
        session.add(record)
        session.flush()
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"confirmation_token": token},
        )

    record = (
        session.query(models.CalendarUpdateToken)
        .filter(
            models.CalendarUpdateToken.user_id == user.id,
            models.CalendarUpdateToken.event_id == event_id,
        )
        .order_by(models.CalendarUpdateToken.created_at.desc())
        .first()
    )
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No pending update")

    token_hash = hashlib.sha256(payload.confirmation_token.encode("utf-8")).hexdigest()
    if token_hash != record.confirmation_hash:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid confirmation token")

    event = tool.update_event(event_id, record.changes)
    session.delete(record)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"calendar_update:{event_id}",
            path=f"/calendar/events/{event_id}",
            method="PATCH",
        )
    )
    if "start" in (record.changes or {}):
        user_model.record_signal(
            session,
            user.id,
            "postponed_event",
            {"event_id": event_id, "changes": record.changes},
        )
    if (record.changes or {}).get("status") == "cancelled":
        user_model.record_signal(
            session,
            user.id,
            "missed_event",
            {"event_id": event_id},
        )
    return CalendarEventRead(**event.__dict__)




@router.get("/today", response_model=list[CalendarEventRead])
def today_agenda(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    tool: CalendarTool = Depends(get_calendar_client),
):
    now = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    end = now.replace(hour=23, minute=59, second=59, microsecond=0)
    events = tool.list(now.isoformat() + "Z", end.isoformat() + "Z")
    for event in events:
        upsert_contacts_from_attendees(session, user, event.attendees)
    return [CalendarEventRead(**event.__dict__) for event in events]


@router.get("/travel_suggestions")
def travel_suggestions(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    account = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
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
    return {
        "questions": [question.__dict__ for question in plan.questions],
        "adjustments": [adjustment.__dict__ for adjustment in plan.adjustments],
    }
@router.post("/invite-message", response_model=TonePreviewResponse)
def invite_message(
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    tone = style.ensure_default_tone_profile(session, user.id)
    input_text = f"{payload.get('title', 'Event')} {payload.get('constraints', '')}".strip()
    context = style.ToneContext(situation=style.infer_situation(input_text))
    work_style = get_or_create_work_style(session, user.id)
    behavior = learning.ensure_behavior_model(session, user.id)
    enforcement = style.enforce_response_style(
        tone_profile=tone,
        recipient_name=payload.get("recipient", "there"),
        stance=f"Calendar invite: {payload.get('title', 'Event')}",
        constraints=payload.get("constraints"),
        input_text=input_text,
        context=context,
        work_style=work_style,
        behavior=behavior,
        explicit_variant="safe",
    )
    result = enforcement.validation
    return TonePreviewResponse(
        score=result.score,
        violations=result.violations,
        suggested_edits=result.suggested_edits,
    )
