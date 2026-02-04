from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models

from ..deps import get_db, require_roles

router = APIRouter(prefix="/devmode", tags=["devmode"])


def _set_devmode(session: Session, enabled: bool) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == "devmode_enabled").first()
    value = "true" if enabled else "false"
    if setting:
        setting.value = value
        session.add(setting)
        return
    session.add(models.Setting(key="devmode_enabled", value=value))


@router.post("/enable")
def enable_devmode(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    _set_devmode(session, True)
    return {"enabled": True}


@router.post("/disable")
def disable_devmode(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    _set_devmode(session, False)
    return {"enabled": False}


@router.get("/status")
def devmode_status(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    setting = session.query(models.Setting).filter(models.Setting.key == "devmode_enabled").first()
    enabled = setting.value.lower() == "true" if setting else False
    return {"enabled": enabled}
