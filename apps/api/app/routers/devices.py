from __future__ import annotations

from datetime import datetime, timedelta
import hashlib
import os
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, device_tokens, models, vault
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

from ..deps import (
    _hash_device_token,
    enforce_kill_switch,
    ensure_device_scopes,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
    require_roles,
)
from .auth import ensure_default_owner

router = APIRouter(prefix="/devices", tags=["devices"])

DEVICE_SCOPE_MAP = {
    "phone": [
        "events:read",
        "hud:read",
        "voice:write",
        "location:write",
        "approvals:read",
        "approvals:write",
        "connectors:read",
        "connectors:write",
        "devices:pair",
    ],
    "glasses": ["events:read", "hud:read", "vision:write", "nav:read"],
    "pi_mic": ["voice:write"],
    "pi_cam": ["vision:write"],
    "desktop": ["events:read", "hud:read", "voice:write", "devices:pair"],
}
PAIRING_NEVER_EXPIRES = os.getenv("JARVIS_PAIRING_NEVER_EXPIRES", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
PAIRING_TTL_MINUTES = int(os.getenv("JARVIS_PAIRING_TOKEN_TTL_MINUTES", "1440"))
ALLOW_EXPIRED_PAIRING_CODES = os.getenv("JARVIS_ALLOW_EXPIRED_PAIRING_CODES", "true").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
_DEFAULT_DELIVERY_CAPS = {
    "can_open_local_paths": False,
    "can_download_files": False,
    "can_render_hud_cards": True,
    "can_open_mail_deeplinks": True,
}
_DEVICE_DELIVERY_OVERRIDES = {
    "phone": {
        "can_download_files": True,
        "can_render_hud_cards": True,
        "can_open_mail_deeplinks": True,
    },
    "desktop": {
        "can_open_local_paths": True,
        "can_download_files": True,
        "can_render_hud_cards": True,
        "can_open_mail_deeplinks": True,
    },
    "glasses": {
        "can_render_hud_cards": True,
    },
}


def _delivery_caps_for_device(device: models.Device) -> dict:
    state = device.state or {}
    existing = state.get("delivery_capabilities")
    if isinstance(existing, dict):
        merged = dict(_DEFAULT_DELIVERY_CAPS)
        merged.update(_DEVICE_DELIVERY_OVERRIDES.get((device.device_type or "").lower(), {}))
        for key in _DEFAULT_DELIVERY_CAPS:
            if key in existing:
                merged[key] = bool(existing[key])
        return merged
    merged = dict(_DEFAULT_DELIVERY_CAPS)
    merged.update(_DEVICE_DELIVERY_OVERRIDES.get((device.device_type or "").lower(), {}))
    return merged


def _set_delivery_caps(device: models.Device, payload: dict) -> dict:
    merged = _delivery_caps_for_device(device)
    for key in _DEFAULT_DELIVERY_CAPS:
        if key in payload:
            merged[key] = bool(payload.get(key))
    state = device.state or {}
    state["delivery_capabilities"] = merged
    device.state = state
    return merged

def _pairing_disabled(session: Session) -> bool:
    setting = session.query(models.Setting).filter(models.Setting.key == "pairing_disabled").first()
    return bool(setting and setting.value.lower() == "true")


def _hash_pairing_code(raw_code: str) -> str:
    return hashlib.sha256(raw_code.encode("utf-8")).hexdigest()


def _consume_pairing_code(session: Session, code: str) -> None:
    if _pairing_disabled(session):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Pairing disabled")
    record = (
        session.query(models.DevicePairingCode)
        .filter(models.DevicePairingCode.code_hash == _hash_pairing_code(code))
        .first()
    )
    if not record:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid pairing code")
    if record.disabled_at:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Pairing disabled")
    # Allow reusing the same code in single-user setups (idempotent app retries).
    if record.expires_at < datetime.utcnow() and not (ALLOW_EXPIRED_PAIRING_CODES or PAIRING_NEVER_EXPIRES):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pairing code expired")
    record.redeemed_at = datetime.utcnow()
    session.add(record)


def _get_single_owner(session: Session) -> models.User:
    ensure_default_owner(session)
    return session.query(models.User).order_by(models.User.id.asc()).first()



def _hash_pairing_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _pairing_payload(pairing_token: str) -> str:
    return f"jarvis-pair:{pairing_token}"


def _short_code(pairing_token: str) -> str:
    return pairing_token.replace("-", "").replace("_", "").replace(".", "")[:6]


def _pairing_expiry(minutes: int) -> datetime:
    if PAIRING_NEVER_EXPIRES:
        return datetime.utcnow() + timedelta(days=3650)
    return datetime.utcnow() + timedelta(minutes=minutes)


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
    user: models.User | None = Depends(get_current_user_optional),
):
    if payload.pairing_code:
        _consume_pairing_code(session, payload.pairing_code)
    elif not user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing pairing code")
    scopes = DEVICE_SCOPE_MAP.get(payload.device_type)
    if not scopes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported device type")
    owner = user or _get_single_owner(session)
    device = models.Device(
        user_id=owner.id,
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
            detail="JARVIS_MASTER_KEY required to encrypt device tokens",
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
    user: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        user.id,
        "delete_data",
        {"kind": "device", "device_id": device_id},
        summary_md=f"Delete device {device_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to delete device"},
        )
    session.query(models.DeviceToken).filter(models.DeviceToken.device_id == device.id).delete()
    session.delete(device)
    return None


@router.post("/pair/start", response_model=DevicePairingStartResponse)
def start_device_pairing(
    payload: DevicePairingStartRequest,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    record = None
    if user:
        token_hash = _hash_device_token(payload.device_token)
        record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
        if not record or record.revoked_at:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device token not found")
        if not record.device or record.device.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device token not owned by user")
    else:
        if not device_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
        ensure_device_scopes(device_token, "devices:pair")
        record = device_token
    if not record.token_enc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device token is not encrypted")

    pairing_token = secrets.token_urlsafe(20)
    pairing = models.DevicePairing(
        device_token_id=record.id,
        pairing_token_hash=_hash_pairing_token(pairing_token),
        created_at=datetime.utcnow(),
        expires_at=_pairing_expiry(PAIRING_TTL_MINUTES),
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
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Pairing token already used")
    if pairing.expires_at < datetime.utcnow() and not PAIRING_NEVER_EXPIRES:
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


@router.get("/{device_id}/capabilities")
def get_device_capabilities(
    device_id: int,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    caps = _delivery_caps_for_device(device)
    if not (device.state or {}).get("delivery_capabilities"):
        _set_delivery_caps(device, caps)
        session.add(device)
    return caps


@router.put("/{device_id}/capabilities")
def put_device_capabilities(
    device_id: int,
    payload: dict,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
    __: None = Depends(enforce_kill_switch),
):
    device = session.get(models.Device, device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    caps = _set_delivery_caps(device, payload or {})
    session.add(device)
    return caps

