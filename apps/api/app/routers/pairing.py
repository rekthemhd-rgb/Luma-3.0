from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import os
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import PairingStartResponse, PairingDisableResponse
from ..deps import get_db, get_device_token_optional, ensure_device_scopes

router = APIRouter(prefix="/pairing", tags=["pairing"])
PAIRING_NEVER_EXPIRES = os.getenv("JARVIS_PAIRING_NEVER_EXPIRES", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
PAIRING_TTL_MINUTES = int(os.getenv("JARVIS_PAIRING_CODE_TTL_MINUTES", "43200"))


def _hash_pairing_code(raw_code: str) -> str:
    return hashlib.sha256(raw_code.encode("utf-8")).hexdigest()


def _pairing_disabled(session: Session) -> bool:
    setting = session.query(models.Setting).filter(models.Setting.key == "pairing_disabled").first()
    return bool(setting and setting.value.lower() == "true")


def _set_pairing_disabled(session: Session, disabled: bool) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == "pairing_disabled").first()
    if setting:
        setting.value = "true" if disabled else "false"
    else:
        setting = models.Setting(key="pairing_disabled", value="true" if disabled else "false")
    session.add(setting)


def _generate_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _pairing_expiry(minutes: int) -> datetime:
    if PAIRING_NEVER_EXPIRES:
        return datetime.utcnow() + timedelta(days=3650)
    return datetime.utcnow() + timedelta(minutes=minutes)


@router.post("/start", response_model=PairingStartResponse)
def pairing_start(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if _pairing_disabled(session):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Pairing disabled")
    existing_devices = session.query(models.Device).count()
    allow_open_pairing = os.getenv("JARVIS_NO_LOGIN", "").strip().lower() in {"1", "true", "yes", "on"}
    if os.getenv("JARVIS_DISABLE_CELERY", "false").strip().lower() == "true":
        allow_open_pairing = True
    if existing_devices > 0 and not device_token and not allow_open_pairing:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing device token")
    if device_token:
        ensure_device_scopes(device_token, "devices:pair")
    code = _generate_code()
    record = models.DevicePairingCode(
        code_hash=_hash_pairing_code(code),
        created_at=datetime.utcnow(),
        expires_at=_pairing_expiry(PAIRING_TTL_MINUTES),
    )
    session.add(record)
    session.flush()
    return PairingStartResponse(pairing_code=code, expires_at=record.expires_at)


@router.post("/disable", response_model=PairingDisableResponse)
def pairing_disable(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(get_device_token_optional),
):
    if not device_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing device token")
    ensure_device_scopes(device_token, "devices:pair")
    _set_pairing_disabled(session, True)
    now = datetime.utcnow()
    session.query(models.DevicePairingCode).filter(models.DevicePairingCode.disabled_at.is_(None)).update(
        {"disabled_at": now},
        synchronize_session=False,
    )
    return PairingDisableResponse(disabled=True)
