from __future__ import annotations

import os
from datetime import datetime, timedelta
import json

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, firetv, home_assistant, models, vault
from libs.core.schemas import FireTvCommandRequest

from .celery_app import celery_app
from .event_bus import event_bus
from .routers.hud import create_hud_card


def execute_firetv_command(
    session: Session,
    user: models.User,
    payload: FireTvCommandRequest,
    source: str,
    client: home_assistant.HomeAssistantClient | None = None,
) -> dict:
    entity_id = payload.entity_id or os.getenv("FIRE_TV_ENTITY_ID")
    if not entity_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Fire TV entity not configured")

    if payload.delay_minutes and payload.delay_minutes > 0:
        if os.getenv("JARVIS_DISABLE_CELERY", "false").lower() == "true":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Delayed commands require celery",
            )
        eta = datetime.utcnow() + timedelta(minutes=payload.delay_minutes)
        celery_app.send_task(
            "worker.firetv_command",
            args=[
                user.id,
                {
                    "command": payload.command,
                    "entity_id": entity_id,
                    "parameters": payload.parameters,
                    "activity": payload.activity,
                },
            ],
            countdown=payload.delay_minutes * 60,
        )
        _log_audit(session, user.id, "firetv_command_scheduled", payload.model_dump(), source)
        create_hud_card(
            session,
            user.id,
            "firetv_command",
            {"command": payload.command, "status": "scheduled", "eta": eta.isoformat()},
            priority=75,
        )
        event_bus.publish(
            "firetv_update",
            {"command": payload.command, "status": "scheduled"},
        )
        return {"status": "scheduled", "scheduled_for": eta}

    if client is None:
        config = (
            session.query(models.HomeAssistantConfig)
            .filter(models.HomeAssistantConfig.user_id == user.id)
            .first()
        )
        if not config:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Home Assistant not configured")
        client = home_assistant.HomeAssistantClient(config.base_url, vault.read_secret(config.token_enc))
    context = {
        "activity": payload.activity,
        "time_of_day": firetv.resolve_time_of_day(),
    }
    try:
        calls = firetv.build_firetv_calls(payload.command, payload.parameters, entity_id, context)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    for call in calls:
        client.call_service(call["domain"], call["service"], call["payload"])
    _log_audit(session, user.id, "firetv_command", payload.model_dump(), source)
    create_hud_card(
        session,
        user.id,
        "firetv_command",
        {"command": payload.command, "status": "executed"},
        priority=70,
    )
    event_bus.publish(
        "firetv_update",
        {"command": payload.command, "status": "executed"},
    )
    return {"status": "executed", "commands": calls}


def _log_audit(session: Session, user_id: int, action: str, payload: dict, source: str) -> None:
    redacted = approvals.redact_payload(payload)
    session.add(
        models.AuditLog(
            actor_id=user_id,
            action=f"{action}:{source}:{json.dumps(redacted, sort_keys=True)}",
            path="firetv",
            method="ACTION",
        )
    )

