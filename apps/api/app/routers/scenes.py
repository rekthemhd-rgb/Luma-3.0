from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.device_driver import CRITICAL_CAPABILITIES, simulate_action
from libs.core.schemas import SceneActivateRequest

from ..deps import enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/scenes", tags=["scenes"])

SCENES = {
    "focus_mode": {"light": {"level": 70}, "climate": {"mode": "cool", "temp": 21}},
    "night_mode": {"light": {"level": 20}, "lock": {"locked": True}, "alarm": {"armed": True}},
    "away_mode": {"light": {"level": 0}, "lock": {"locked": True}, "alarm": {"armed": True}},
}


@router.post("/activate")
def activate_scene(
    payload: SceneActivateRequest,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    if payload.scene not in SCENES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scene not found")

    scene_actions = SCENES[payload.scene]
    if any(cap in CRITICAL_CAPABILITIES for cap in scene_actions) and not payload.confirmed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Confirmation required")

    devices = session.query(models.Device).all()
    for device in devices:
        state = device.state or {}
        for capability, cap_state in scene_actions.items():
            if device.capabilities and capability not in device.capabilities:
                continue
            state = simulate_action(device, capability, cap_state)
        device.state = state
        session.add(device)

    return {"scene": payload.scene, "devices_updated": len(devices)}
