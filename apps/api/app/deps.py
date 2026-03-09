from __future__ import annotations

from datetime import datetime
import hashlib

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.database import get_session
from libs.core.security import decode_token


def get_db() -> Session:
    with get_session() as session:
        yield session


def _hash_device_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def get_device_token(
    device_token: str = Header(..., alias="X-Device-Token"),
    session: Session = Depends(get_db),
) -> models.DeviceToken:
    token_hash = _hash_device_token(device_token)
    record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
    if not record or record.revoked_at:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device token")
    record.last_used_at = datetime.utcnow()
    session.add(record)
    return record


def get_device_token_optional(
    device_token: str | None = Header(None, alias="X-Device-Token"),
    session: Session = Depends(get_db),
) -> models.DeviceToken | None:
    if not device_token:
        return None
    token_hash = _hash_device_token(device_token)
    record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
    if not record or record.revoked_at:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device token")
    record.last_used_at = datetime.utcnow()
    session.add(record)
    return record


def _resolve_user_from_device_token(session: Session, device_token: models.DeviceToken) -> models.User:
    device = session.get(models.Device, device_token.device_id)
    if not device:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device not found")
    user = session.get(models.User, device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


def _resolve_user_from_authorization(session: Session, authorization: str) -> models.User:
    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authorization header")
    token = parts[1].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid authorization header")
    try:
        claims = decode_token(token)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")
    email = claims.get("sub")
    if not email:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token subject")
    user = session.query(models.User).filter(models.User.email == email).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user


def get_current_user(
    device_token: str | None = Header(None, alias="X-Device-Token"),
    authorization: str | None = Header(None, alias="Authorization"),
    session: Session = Depends(get_db),
) -> models.User:
    if device_token:
        token_hash = _hash_device_token(device_token)
        record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
        if not record or record.revoked_at:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device token")
        record.last_used_at = datetime.utcnow()
        session.add(record)
        return _resolve_user_from_device_token(session, record)
    if authorization:
        return _resolve_user_from_authorization(session, authorization)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing authentication")


def get_current_user_optional(
    device_token: str | None = Header(None, alias="X-Device-Token"),
    authorization: str | None = Header(None, alias="Authorization"),
    session: Session = Depends(get_db),
) -> models.User | None:
    if device_token:
        token_hash = _hash_device_token(device_token)
        record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
        if not record or record.revoked_at:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid device token")
        record.last_used_at = datetime.utcnow()
        session.add(record)
        return _resolve_user_from_device_token(session, record)
    if authorization:
        return _resolve_user_from_authorization(session, authorization)
    return None


def require_roles(*roles: models.UserRole):
    def dependency(user: models.User = Depends(get_current_user)) -> models.User:
        if user.role not in roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
        return user

    return dependency


def require_device_scopes(*scopes: str):
    def dependency(device_token: models.DeviceToken = Depends(get_device_token)) -> models.DeviceToken:
        token_scopes = set(device_token.scopes or [])
        missing = [scope for scope in scopes if scope not in token_scopes]
        if missing:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device token missing scopes")
        return device_token

    return dependency


def ensure_device_scopes(device_token: models.DeviceToken, *scopes: str) -> None:
    token_scopes = set(device_token.scopes or [])
    missing = [scope for scope in scopes if scope not in token_scopes]
    if missing:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Device token missing scopes")


def enforce_kill_switch(session: Session = Depends(get_db)) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == "kill_switch").first()
    if setting and setting.value.lower() == "true":
        raise HTTPException(status_code=status.HTTP_423_LOCKED, detail="Kill switch is enabled")
