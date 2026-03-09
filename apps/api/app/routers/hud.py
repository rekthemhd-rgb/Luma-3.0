from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import HudAckRequest, HudCardRead, HudPinRequest, HudStateRead

from libs.core.database import get_session

from ..deps import (
    _hash_device_token,
    ensure_device_scopes,
    get_current_user,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
)

router = APIRouter(prefix="/hud", tags=["hud"])


def _expire_cards(cards: list[models.HudCard], now: datetime) -> None:
    for card in cards:
        payload = card.payload_json or {}
        ttl_ms = payload.get("ttl_ms")
        pinned = payload.get("pinned", False)
        if ttl_ms and not pinned:
            expires_at = card.created_at + timedelta(milliseconds=int(ttl_ms))
            if now > expires_at:
                card.status = models.HudCardStatus.ACKED
                card.acknowledged_at = now


def _active_cards(session: Session, user_id: int, limit: int = 50) -> list[models.HudCard]:
    now = datetime.utcnow()
    cards = (
        session.query(models.HudCard)
        .filter(models.HudCard.user_id == user_id, models.HudCard.status == models.HudCardStatus.ACTIVE)
        .order_by(models.HudCard.priority.desc(), models.HudCard.created_at.desc())
        .limit(limit)
        .all()
    )
    _expire_cards(cards, now)
    for card in cards:
        if card.status == models.HudCardStatus.ACKED:
            session.add(card)
    return [card for card in cards if card.status == models.HudCardStatus.ACTIVE]


def create_hud_card(
    session: Session,
    user_id: int,
    card_type: str,
    payload: dict,
    priority: int = 50,
) -> models.HudCard:
    card = models.HudCard(
        user_id=user_id,
        card_type=card_type,
        payload_json=payload,
        priority=priority,
        status=models.HudCardStatus.ACTIVE,
    )
    session.add(card)
    session.flush()
    return card


def _resolve_device_user(session: Session, device_token: models.DeviceToken) -> models.User:
    if not device_token.device or not device_token.device.user_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device is not assigned to a user")
    user = session.get(models.User, device_token.device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device user not found")
    return user


def _resolve_user(
    session: Session,
    user: models.User | None,
    device_token: models.DeviceToken | None,
    *scopes: str,
) -> models.User:
    if user:
        return user
    if not device_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
    ensure_device_scopes(device_token, *scopes)
    return _resolve_device_user(session, device_token)


@router.get("/state", response_model=HudStateRead)
def hud_state(
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user = _resolve_user(session, user, device_token, "hud:read")
    active_cards = (
        session.query(models.HudCard)
        .filter(models.HudCard.user_id == user.id, models.HudCard.status == models.HudCardStatus.ACTIVE)
        .count()
    )
    pending_approvals = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user.id,
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .count()
    )
    return HudStateRead(active_cards=active_cards, pending_approvals=pending_approvals)


@router.get("/cards", response_model=list[HudCardRead])
def list_cards(
    limit: int = 20,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user = _resolve_user(session, user, device_token, "hud:read")
    cards = _active_cards(session, user.id, limit=limit)
    return [HudCardRead.model_validate(card) for card in cards]


@router.post("/ack", response_model=HudCardRead)
def ack_card(
    payload: HudAckRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user = _resolve_user(session, user, device_token, "hud:read")
    card = session.get(models.HudCard, payload.card_id)
    if not card or card.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    card.status = models.HudCardStatus.ACKED
    card.acknowledged_at = datetime.utcnow()
    session.add(card)
    return HudCardRead.model_validate(card)


@router.post("/pin", response_model=HudCardRead)
def pin_card(
    payload: HudPinRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user = _resolve_user(session, user, device_token, "hud:read")
    card = session.get(models.HudCard, payload.card_id)
    if not card or card.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    payload_json = card.payload_json or {}
    payload_json["pinned"] = True
    card.payload_json = payload_json
    session.add(card)
    return HudCardRead.model_validate(card)


@router.post("/unpin", response_model=HudCardRead)
def unpin_card(
    payload: HudPinRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    user = _resolve_user(session, user, device_token, "hud:read")
    card = session.get(models.HudCard, payload.card_id)
    if not card or card.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")
    payload_json = card.payload_json or {}
    payload_json["pinned"] = False
    card.payload_json = payload_json
    session.add(card)
    return HudCardRead.model_validate(card)


@router.websocket("/ws")
async def hud_stream(websocket: WebSocket):
    await websocket.accept()
    token = websocket.query_params.get("device_token")
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    token_hash = _hash_device_token(token)
    with get_session() as session:
        record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
        if not record or record.revoked_at:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        scopes = set(record.scopes or [])
        if "hud:read" not in scopes:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
        device = session.get(models.Device, record.device_id)
        user_id = device.user_id if device else None
    if not user_id:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    try:
        with get_session() as session:
            cards = _active_cards(session, user_id, limit=50)
            payload = [HudCardRead.model_validate(card).model_dump() for card in cards]
        await websocket.send_json(payload)
        while True:
            with get_session() as session:
                cards = _active_cards(session, user_id, limit=50)
                payload = [HudCardRead.model_validate(card).model_dump() for card in cards]
            await websocket.send_json(payload)
            await asyncio.sleep(0.25)
    except WebSocketDisconnect:
        return
