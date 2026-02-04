from __future__ import annotations

from datetime import datetime
import hashlib

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import capture, models
from libs.core.schemas import (
    CapturePersistRequest,
    CapturePersistResponse,
    CaptureSegmentCreate,
    CaptureStatusRead,
    CaptureWipeResponse,
    ConversationSummaryRead,
)

from ..deps import get_current_user, get_db
from .hud import create_hud_card

router = APIRouter(prefix="/capture", tags=["capture"])

_VALID_MODES = {"summary", "todos", "full_summary"}


def _set_listening_indicator(session: Session, user_id: int, active: bool) -> None:
    if active:
        existing = (
            session.query(models.HudCard)
            .filter(
                models.HudCard.user_id == user_id,
                models.HudCard.card_type == "overlay_hint",
                models.HudCard.status == models.HudCardStatus.ACTIVE,
            )
            .all()
        )
        for card in existing:
            payload = card.payload_json or {}
            if payload.get("text") == "Listening...":
                return
        create_hud_card(
            session,
            user_id,
            "overlay_hint",
            {"text": "Listening...", "pinned": True},
            priority=70,
        )
        return
    cards = (
        session.query(models.HudCard)
        .filter(
            models.HudCard.user_id == user_id,
            models.HudCard.card_type == "overlay_hint",
            models.HudCard.status == models.HudCardStatus.ACTIVE,
        )
        .all()
    )
    now = datetime.utcnow()
    for card in cards:
        payload = card.payload_json or {}
        if payload.get("text") == "Listening...":
            card.status = models.HudCardStatus.ACKED
            card.acknowledged_at = now
            session.add(card)


@router.get("/status", response_model=CaptureStatusRead)
def capture_status(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    state = capture.get_state(session, user.id)
    return CaptureStatusRead(
        listening=state.listening,
        multi_speaker=state.detector.multi_speaker,
        persistence_locked=state.lock.locked,
        unlock_pending=state.lock.unlock_pending,
        buffer_entries=len(state.buffer),
        buffer_chars=state.buffer.char_count,
        last_persisted_at=state.last_persisted_at,
    )


@router.post("/segment", response_model=CaptureStatusRead)
def capture_segment(
    payload: CaptureSegmentCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    state = capture.add_segment(session, user.id, payload.text, payload.ts)
    if state.listening:
        _set_listening_indicator(session, user.id, True)
    return CaptureStatusRead(
        listening=state.listening,
        multi_speaker=state.detector.multi_speaker,
        persistence_locked=state.lock.locked,
        unlock_pending=state.lock.unlock_pending,
        buffer_entries=len(state.buffer),
        buffer_chars=state.buffer.char_count,
        last_persisted_at=state.last_persisted_at,
    )


@router.post("/persist", response_model=CapturePersistResponse)
def capture_persist(
    payload: CapturePersistRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    mode = payload.mode
    if mode not in _VALID_MODES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid persist mode")
    state = capture.get_state(session, user.id)
    if len(state.buffer) == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No buffered transcript")
    if not capture.request_unlock(state, mode):
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Persistence locked. Confirmation required.",
        )
    session_record, summary, entries = capture.persist(session, user.id, mode)
    now = session_record.ended_at or datetime.utcnow()
    digest = capture.buffer_hash(entries) if entries else hashlib.sha256(b"").hexdigest()
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=(
                "capture_persist:"
                f"mode:{mode}:entries:{len(entries)}:"
                f"hash:{digest}"
            ),
            path="/capture/persist",
            method="POST",
        )
    )
    create_hud_card(
        session,
        user.id,
        "overlay_hint",
        {"text": "Stored.", "ttl_ms": 2000, "pinned": False},
        priority=70,
    )
    return CapturePersistResponse(
        session_id=session_record.id,
        summary=ConversationSummaryRead.model_validate(summary),
        persisted_at=now,
    )


@router.post("/wipe", response_model=CaptureWipeResponse)
def capture_wipe(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    state = capture.get_state(session, user.id)
    entries = capture.wipe(session, user.id, state)
    digest = capture.buffer_hash(entries) if entries else hashlib.sha256(b"").hexdigest()
    _set_listening_indicator(session, user.id, False)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"capture_wipe:entries:{len(entries)}:hash:{digest}",
            path="/capture/wipe",
            method="POST",
        )
    )
    return CaptureWipeResponse(wiped=True)
