from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import device_tokens, models, vault
from libs.core.device_driver import is_critical, simulate_action
from libs.core.schemas import (
    DeviceActionRequest,
    DeviceCreate,
    DevicePairingCompleteRequest,
    DevicePairingCompleteResponse,
    DevicePairingStartRequest,
    DevicePairingStartResponse,
    DeviceRevokeResponse,
    DeviceRead,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    DeviceTokenRotateResponse,
)

from ..deps import _hash_device_token, enforce_kill_switch, get_db, require_roles

router = APIRouter(prefix="/devices", tags=["devices"])

DEVICE_SCOPE_MAP = {
    "phone": ["events:read", "hud:read", "voice:write", "location:write", "approvals:write"],
    "glasses": ["events:read", "hud:read", "vision:write", "nav:read"],
    "pi_mic": ["voice:write"],
    "pi_cam": ["vision:write"],
    "desktop": ["events:read", "hud:read", "voice:write"],
}
PAIRING_TTL_MINUTES = 15


def _hash_pairing_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _pairing_payload(pairing_token: str) -> str:
    return f"atlas-pair:{pairing_token}"


def _short_code(pairing_token: str) -> str:
    return pairing_token.replace("-", "").replace("_", "").replace(".", "")[:6]


@router.get("", response_model=list[DeviceRead])
def list_devices(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    return session.query(models.Device).all()


@router.post("/register", response_model=DeviceRegisterResponse, status_code=status.HTTP_201_CREATED)
def register_device(
    payload: DeviceRegisterRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    scopes = DEVICE_SCOPE_MAP.get(payload.device_type)
    if not scopes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported device type")
    device = models.Device(
        user_id=user.id,
        name=payload.name,
        device_type=payload.device_type,
        state={},
    )
    session.add(device)
    session.flush()
    try:
        raw_token, _ = device_tokens.create_device_token(session, device.id, scopes)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="ATLAS_MASTER_KEY required to encrypt device tokens",
        ) from exc
    return DeviceRegisterResponse(token=raw_token, scopes=scopes, device=DeviceRead.model_validate(device))


@router.post("", response_model=DeviceRead, status_code=status.HTTP_201_CREATED)
def create_device(
    payload: DeviceCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = models.Device(
        name=payload.name,
        description=payload.description,
        device_type=payload.device_type,
        location=payload.location,
        capabilities=payload.capabilities,
        state=payload.state or {},
    )
    session.add(device)
    session.flush()
    return device


@router.get("/{device_id}", response_model=DeviceRead)
def get_device(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return device


@router.put("/{device_id}", response_model=DeviceRead)
def update_device(
    device_id: int,
    payload: DeviceCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    device.name = payload.name
    device.description = payload.description
    device.device_type = payload.device_type
    device.location = payload.location
    device.capabilities = payload.capabilities
    device.state = payload.state or device.state
    session.add(device)
    return device


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_device(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    session.query(models.DeviceToken).filter(models.DeviceToken.device_id == device.id).delete()
    session.delete(device)
    return None


@router.post("/pair/start", response_model=DevicePairingStartResponse)
def start_device_pairing(
    payload: DevicePairingStartRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    token_hash = _hash_device_token(payload.device_token)
    record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
    if not record or record.revoked_at:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device token not found")
    if not record.device or record.device.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device token not owned by user")
    if not record.token_enc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device token is not encrypted")

    pairing_token = secrets.token_urlsafe(20)
    pairing = models.DevicePairing(
        device_token_id=record.id,
        pairing_token_hash=_hash_pairing_token(pairing_token),
        created_at=datetime.utcnow(),
        expires_at=datetime.utcnow() + timedelta(minutes=PAIRING_TTL_MINUTES),
    )
    session.add(pairing)
    session.flush()
    return DevicePairingStartResponse(
        pairing_token=pairing_token,
        short_code=_short_code(pairing_token),
        qr_payload=_pairing_payload(pairing_token),
        expires_at=pairing.expires_at,
    )


@router.post("/pair/complete", response_model=DevicePairingCompleteResponse)
def complete_device_pairing(
    payload: DevicePairingCompleteRequest,
    session: Session = Depends(get_db),
):
    token_hash = _hash_pairing_token(payload.pairing_token)
    pairing = (
        session.query(models.DevicePairing)
        .filter(models.DevicePairing.pairing_token_hash == token_hash)
        .first()
    )
    if not pairing:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pairing token not found")
    if pairing.redeemed_at:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pairing token already redeemed")
    if pairing.expires_at < datetime.utcnow():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pairing token expired")
    record = session.get(models.DeviceToken, pairing.device_token_id)
    if not record or record.revoked_at:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device token not found")
    if not record.token_enc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device token is not encrypted")

    device_token = vault.read_secret(record.token_enc)
    pairing.redeemed_at = datetime.utcnow()
    session.add(pairing)
    return DevicePairingCompleteResponse(device_token=device_token, scopes=record.scopes or [])


@router.post("/{device_id}/token/rotate", response_model=DeviceTokenRotateResponse)
def rotate_device_token(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    now = datetime.utcnow()
    tokens = session.query(models.DeviceToken).filter(models.DeviceToken.device_id == device.id).all()
    scopes = None
    for token in tokens:
        if token.revoked_at is None:
            token.revoked_at = now
            session.add(token)
        if scopes is None and token.scopes:
            scopes = token.scopes
    if scopes is None:
        scopes = DEVICE_SCOPE_MAP.get(device.device_type or "")
    if not scopes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unable to resolve device scopes")
    raw_token, _ = device_tokens.create_device_token(session, device.id, scopes)
    return DeviceTokenRotateResponse(token=raw_token, scopes=scopes, device=DeviceRead.model_validate(device))


@router.post("/{device_id}/revoke", response_model=DeviceRevokeResponse)
def revoke_device(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    now = datetime.utcnow()
    session.query(models.DeviceToken).filter(models.DeviceToken.device_id == device.id).update(
        {"revoked_at": now},
        synchronize_session=False,
    )
    state = device.state or {}
    state["revoked"] = True
    device.state = state
    session.add(device)
    return DeviceRevokeResponse(revoked=True)


@router.get("/{device_id}/state")
def get_device_state(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return {"state": device.state or {}}


@router.post("/{device_id}/action")
def device_action(
    device_id: int,
    payload: DeviceActionRequest,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    if is_critical(payload.capability) and not payload.confirmed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Confirmation required")
    if device.capabilities and payload.capability not in device.capabilities:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Capability not supported")
    try:
        device.state = simulate_action(device, payload.capability, payload.state)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    session.add(device)
    return {"state": device.state}
