from __future__ import annotations

from collections import deque
from datetime import datetime
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import governance, home_assistant, models, vault
from libs.core.schemas import (
    FireTvCommandRequest,
    FireTvCommandResponse,
    HomeAssistantConfigRead,
    HomeAssistantConfigUpdate,
    SmartHomeActionRequest,
)

from ..firetv_control import execute_firetv_command
from ..deps import get_current_user, get_db
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/smarthome", tags=["smarthome"])

_RATE_LIMIT_WINDOW = 60
_RATE_LIMIT_COUNT = 30
_REQUEST_LOG: dict[int, deque[float]] = {}


def _rate_limit(user_id: int) -> None:
    now = time.monotonic()
    history = _REQUEST_LOG.setdefault(user_id, deque())
    while history and now - history[0] > _RATE_LIMIT_WINDOW:
        history.popleft()
    if len(history) >= _RATE_LIMIT_COUNT:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Rate limit exceeded")
    history.append(now)


def _get_ha_client(session: Session, user: models.User) -> home_assistant.HomeAssistantClient:
    config = (
        session.query(models.HomeAssistantConfig)
        .filter(models.HomeAssistantConfig.user_id == user.id)
        .first()
    )
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Home Assistant not configured")
    token = vault.read_secret(config.token_enc)
    return home_assistant.HomeAssistantClient(config.base_url, token)


def _get_ha_client_dep(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
) -> home_assistant.HomeAssistantClient:
    return _get_ha_client(session, user)


@router.post("/config", response_model=HomeAssistantConfigRead)
def update_config(
    payload: HomeAssistantConfigUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    secret = vault.store_secret(payload.token)
    config = (
        session.query(models.HomeAssistantConfig)
        .filter(models.HomeAssistantConfig.user_id == user.id)
        .first()
    )
    now = datetime.utcnow()
    if config:
        config.base_url = payload.base_url
        config.token_enc = secret.ciphertext
        config.updated_at = now
    else:
        config = models.HomeAssistantConfig(
            user_id=user.id,
            base_url=payload.base_url,
            token_enc=secret.ciphertext,
            created_at=now,
            updated_at=now,
        )
        session.add(config)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action="smarthome_config_updated",
            path="/smarthome/config",
            method="POST",
        )
    )
    return HomeAssistantConfigRead.model_validate(config)


@router.get("/entities")
def list_entities(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: home_assistant.HomeAssistantClient = Depends(_get_ha_client_dep),
):
    _rate_limit(user.id)
    entities = client.list_entities()
    for entity in entities:
        device = (
            session.query(models.Device)
            .filter(models.Device.entity_id == entity.entity_id)
            .first()
        )
        name = entity.attributes.get("friendly_name") or entity.entity_id
        domain = entity.entity_id.split(".")[0]
        state_payload = {"state": entity.state, "attributes": entity.attributes}
        if device:
            device.name = name
            device.capabilities = [domain]
            device.state = state_payload
        else:
            session.add(
                models.Device(
                    name=name,
                    entity_id=entity.entity_id,
                    description=entity.attributes.get("device_class"),
                    capabilities=[domain],
                    state=state_payload,
                )
            )
    event_bus.publish("smarthome_update", {"status": "synced"})
    return [
        {
            "entity_id": entity.entity_id,
            "state": entity.state,
            "attributes": entity.attributes,
        }
        for entity in entities
    ]


@router.get("/scenes")
def list_scenes(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: home_assistant.HomeAssistantClient = Depends(_get_ha_client_dep),
):
    _rate_limit(user.id)
    scenes = [entity for entity in client.list_entities() if entity.entity_id.startswith("scene.")]
    return [{"entity_id": scene.entity_id, "name": scene.attributes.get("friendly_name")} for scene in scenes]


@router.post("/scene")
def trigger_scene(
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: home_assistant.HomeAssistantClient = Depends(_get_ha_client_dep),
):
    entity_id = payload.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing entity_id")
    _rate_limit(user.id)
    client.call_service("scene", "turn_on", {"entity_id": entity_id})
    create_hud_card(
        session,
        user.id,
        "smarthome_scene",
        {"entity_id": entity_id, "status": "triggered"},
        priority=60,
    )
    event_bus.publish("smarthome_update", {"status": "scene_triggered", "entity_id": entity_id})
    return {"status": "triggered"}


@router.post("/action")
def call_action(
    payload: SmartHomeActionRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    _rate_limit(user.id)
    approval = governance.request_action_intent(
        session,
        user.id,
        "smarthome_action",
        payload.model_dump(),
        summary_md=f"Smart-home action {payload.domain}.{payload.service}",
    )
    create_hud_card(
        session,
        user.id,
        "approval_request",
        {"approval_id": approval.id, "summary": approval.summary_md},
        priority=90,
    )
    event_bus.publish("new_approval", {"approval_id": approval.id, "action_type": "smarthome_action"})
    return {"status": "pending_approval", "approval_id": approval.id}


@router.post("/firetv", response_model=FireTvCommandResponse)
def firetv_command(
    payload: FireTvCommandRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: home_assistant.HomeAssistantClient = Depends(_get_ha_client_dep),
):
    _rate_limit(user.id)
    result = execute_firetv_command(session, user, payload, source="smarthome", client=client)
    return FireTvCommandResponse(
        status=result["status"],
        scheduled_for=result.get("scheduled_for"),
        commands=result.get("commands"),
    )

