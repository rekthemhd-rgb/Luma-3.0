from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import SmalltalkLogRead, SmalltalkSetting

from ..deps import get_current_user, get_db, require_roles

router = APIRouter(prefix="/settings", tags=["smalltalk"])


@router.get("/smalltalk", response_model=SmalltalkSetting)
def get_smalltalk_setting(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    setting = session.query(models.Setting).filter(models.Setting.key == "smalltalk_enabled").first()
    enabled = setting.value.lower() == "true" if setting else True
    return SmalltalkSetting(enabled=enabled)


@router.post("/smalltalk", response_model=SmalltalkSetting)
def set_smalltalk_setting(
    payload: SmalltalkSetting,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    setting = session.query(models.Setting).filter(models.Setting.key == "smalltalk_enabled").first()
    if not setting:
        setting = models.Setting(key="smalltalk_enabled", value="true")
        session.add(setting)
        session.flush()
    setting.value = "true" if payload.enabled else "false"
    session.add(setting)
    return SmalltalkSetting(enabled=payload.enabled)


history_router = APIRouter(prefix="/smalltalk", tags=["smalltalk"])


@history_router.get("/history", response_model=list[SmalltalkLogRead])
def get_smalltalk_history(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return (
        session.query(models.SmalltalkLog)
        .filter(models.SmalltalkLog.user_id == user.id)
        .order_by(models.SmalltalkLog.created_at.desc())
        .limit(50)
        .all()
    )
