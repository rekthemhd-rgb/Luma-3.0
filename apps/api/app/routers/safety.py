from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models

from ..deps import get_db, require_roles

router = APIRouter(prefix="/safety", tags=["safety"])


@router.get("/status")
def safety_status(session: Session = Depends(get_db)):
    setting = session.query(models.Setting).filter(models.Setting.key == "kill_switch").first()
    enabled = setting.value.lower() == "true" if setting else False
    return {"kill_switch": enabled}


@router.post("/kill_switch")
def set_kill_switch(
    payload: dict,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    enabled = payload.get("enabled")
    if enabled is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing enabled flag")

    setting = session.query(models.Setting).filter(models.Setting.key == "kill_switch").first()
    if not setting:
        setting = models.Setting(key="kill_switch", value="false")
        session.add(setting)
        session.flush()
    setting.value = "true" if bool(enabled) else "false"
    session.add(setting)
    return {"kill_switch": setting.value == "true"}
