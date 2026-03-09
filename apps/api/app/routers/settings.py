from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy_policy, models
from libs.core.schemas import AutonomyPolicyRead, AutonomyPolicyUpdate, SettingCreate, SettingRead

from ..deps import get_db, get_device_token, require_roles

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=list[SettingRead])
def list_settings(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    return session.query(models.Setting).all()


@router.post("", response_model=SettingRead, status_code=status.HTTP_201_CREATED)
def create_setting(
    payload: SettingCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    existing = session.query(models.Setting).filter(models.Setting.key == payload.key).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Setting exists")
    setting = models.Setting(key=payload.key, value=payload.value)
    session.add(setting)
    session.flush()
    return setting


@router.put("/{setting_id}", response_model=SettingRead)
def update_setting(
    setting_id: int,
    payload: SettingCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    setting = session.get(models.Setting, setting_id)
    if not setting:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Setting not found")
    setting.key = payload.key
    setting.value = payload.value
    session.add(setting)
    return setting


@router.get("/autonomy", response_model=AutonomyPolicyRead)
def get_autonomy_policy(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(get_device_token),
):
    policy = autonomy_policy.load_policy(session, device_token.device_id)
    return AutonomyPolicyRead(**policy)


@router.patch("/autonomy", response_model=AutonomyPolicyRead)
def update_autonomy_policy(
    payload: AutonomyPolicyUpdate,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(get_device_token),
):
    policy = autonomy_policy.load_policy(session, device_token.device_id)
    updates = payload.model_dump(exclude_unset=True)
    updated = autonomy_policy.apply_updates(policy, updates)
    autonomy_policy.save_policy(session, device_token.device_id, updated)
    return AutonomyPolicyRead(**updated)
