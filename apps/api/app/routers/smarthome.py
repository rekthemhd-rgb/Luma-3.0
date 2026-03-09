from __future__ import annotations

from collections import deque
from datetime import datetime
import os
import time

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, governance, home_assistant, models, vault, hue_client
from libs.core.schemas import (
    FireTvCommandRequest,
    FireTvCommandResponse,
    HomeAssistantConfigRead,
    HomeAssistantConfigUpdate,
    SmartHomeActionRequest,
    HueConfigRead,
    HueConfigUpdate,
    HueActionRequest,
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





def _get_hue_client(session: Session, user: models.User) -> hue_client.HueClient:
    config = (
        session.query(models.HueBridgeConfig)
        .filter(models.HueBridgeConfig.user_id == user.id)
        .first()
    )
    if not config:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Hue not configured")
    token = vault.read_secret(config.token_enc)
    return hue_client.HueClient(config.bridge_ip, token)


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
    devmode = os.getenv("JARVIS_DISABLE_CELERY", "").lower() == "true"
    if not devmode:
        approval = autonomy.ensure_approved_or_request(
            session,
            user.id,
            "smarthome_action",
            {"domain": "scene", "service": "turn_on", "entity_id": entity_id},
            summary_md=f"Smart-home scene trigger {entity_id}",
        )
        if approval:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"approval_id": approval.id, "message": "Approval required"},
            )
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




@router.get("/hue/discover")
def hue_discover(user: models.User = Depends(get_current_user)):
    bridges = hue_client.HueClient.discover()
    return [{"id": bridge.id, "ip": bridge.ip} for bridge in bridges]


@router.post("/hue/create_user")
def hue_create_user(
    payload: dict,
    user: models.User = Depends(get_current_user),
):
    bridge_ip = payload.get("bridge_ip")
    if not bridge_ip:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing bridge_ip")
    try:
        username = hue_client.HueClient.create_user(bridge_ip)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return {"username": username}


@router.post("/hue/config", response_model=HueConfigRead)
def hue_config(
    payload: HueConfigUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    secret = vault.store_secret(payload.username)
    config = (
        session.query(models.HueBridgeConfig)
        .filter(models.HueBridgeConfig.user_id == user.id)
        .first()
    )
    now = datetime.utcnow()
    if config:
        config.bridge_ip = payload.bridge_ip
        config.token_enc = secret.ciphertext
        config.updated_at = now
    else:
        config = models.HueBridgeConfig(
            user_id=user.id,
            bridge_ip=payload.bridge_ip,
            token_enc=secret.ciphertext,
            created_at=now,
            updated_at=now,
        )
        session.add(config)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action="hue_config_updated",
            path="/smarthome/hue/config",
            method="POST",
        )
    )
    return HueConfigRead.model_validate(config)


@router.get("/hue/lights")
def hue_lights(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    client = _get_hue_client(session, user)
    lights = client.list_lights()
    return [light.__dict__ for light in lights]


@router.get("/hue/scenes")
def hue_scenes(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    client = _get_hue_client(session, user)
    scenes = client.list_scenes()
    return [scene.__dict__ for scene in scenes]


@router.post("/hue/action")
def hue_action(
    payload: HueActionRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    client = _get_hue_client(session, user)
    if payload.scene_id:
        approval = autonomy.ensure_approved_or_request(
            session,
            user.id,
            "smarthome_action",
            {"scene_id": payload.scene_id, "provider": "hue"},
            summary_md=f"Hue scene {payload.scene_id}",
        )
        if approval:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"approval_id": approval.id, "message": "Approval required"},
            )
        client.activate_scene(payload.scene_id)
        return {"status": "scene_triggered"}
    if payload.light_id and payload.on is not None:
        approval = autonomy.ensure_approved_or_request(
            session,
            user.id,
            "smarthome_action",
            {"light_id": payload.light_id, "on": payload.on, "provider": "hue"},
            summary_md=f"Hue light {payload.light_id} set {payload.on}",
        )
        if approval:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"approval_id": approval.id, "message": "Approval required"},
            )
        client.set_light_state(payload.light_id, payload.on)
        return {"status": "light_updated"}
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing action")
@router.post("/firetv", response_model=FireTvCommandResponse)
def firetv_command(
    payload: FireTvCommandRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: home_assistant.HomeAssistantClient = Depends(_get_ha_client_dep),
):
    _rate_limit(user.id)
    # Immediate media commands are treated as low-risk device operations.
    if payload.delay_minutes and payload.delay_minutes > 0:
        approval = autonomy.ensure_approved_or_request(
            session,
            user.id,
            "firetv_command",
            payload.model_dump(),
            summary_md=f"Fire TV command: {payload.command}",
        )
        if approval:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"approval_id": approval.id, "message": "Approval required"},
            )
    result = execute_firetv_command(session, user, payload, source="smarthome", client=client)
    return FireTvCommandResponse(
        status=result["status"],
        scheduled_for=result.get("scheduled_for"),
        commands=result.get("commands"),
    )

