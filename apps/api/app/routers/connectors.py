from __future__ import annotations

import os
from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import models, google_oauth
from libs.core.crypto import encrypt
from libs.core.schemas import OAuthAccountRead

from ..deps import (
    ensure_device_scopes,
    get_current_user_optional,
    get_db,
    get_device_token_optional,
)

router = APIRouter(prefix="/connectors", tags=["connectors"])

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar",
]
MICROSOFT_SCOPES = ["https://graph.microsoft.com/Mail.Read", "https://graph.microsoft.com/Calendars.ReadWrite"]


@router.get("", response_model=list[OAuthAccountRead])
def list_connectors(
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    resolved_user = user
    if device_token:
        ensure_device_scopes(device_token, "connectors:read")
        if not device_token.device or not device_token.device.user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device not assigned")
        resolved_user = session.get(models.User, device_token.device.user_id)
    if not resolved_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")
    return session.query(models.OAuthAccount).filter(models.OAuthAccount.user_id == resolved_user.id).all()


@router.post("/{provider}/start")
def start_connector(
    provider: str,
    session: Session = Depends(get_db),
    user: models.User | None = Depends(get_current_user_optional),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    if provider not in {"google", "microsoft"}:
        raise HTTPException(status_code=404, detail="Unknown provider")

    resolved_user = user
    if device_token:
        ensure_device_scopes(device_token, "connectors:write")
        if not device_token.device or not device_token.device.user_id:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device not assigned")
        resolved_user = session.get(models.User, device_token.device.user_id)
    if not resolved_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")

    if provider == "google":
        client_id = os.getenv("GOOGLE_CLIENT_ID", "")
        redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/connectors/google/callback")
        scopes = GOOGLE_SCOPES
        auth_url = "https://accounts.google.com/o/oauth2/v2/auth"
    else:
        client_id = os.getenv("MICROSOFT_CLIENT_ID", "")
        redirect_uri = os.getenv("MICROSOFT_REDIRECT_URI", "http://localhost:8000/connectors/microsoft/callback")
        scopes = MICROSOFT_SCOPES
        auth_url = "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"

    if not client_id:
        raise HTTPException(status_code=400, detail="Missing client id")

    params = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": " ".join(scopes),
        "state": f"user:{resolved_user.id}",
        "access_type": "offline",
        "prompt": "select_account consent",
    }
    return {"auth_url": f"{auth_url}?{urlencode(params)}"}


@router.get("/{provider}/callback", response_model=OAuthAccountRead)
def callback_connector(
    provider: str,
    code: str = Query(...),
    state: str | None = Query(default=None),
    session: Session = Depends(get_db),
):
    if provider not in {"google", "microsoft"}:
        raise HTTPException(status_code=404, detail="Unknown provider")

    resolved_user = None
    if not resolved_user and state and state.startswith("user:"):
        try:
            user_id = int(state.split("user:", 1)[1])
        except ValueError:
            user_id = None
        if user_id:
            resolved_user = session.get(models.User, user_id)
    if not resolved_user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing credentials")

    if provider == "google":
        client_id = os.getenv("GOOGLE_CLIENT_ID", "")
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "")
        redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/connectors/google/callback")
        if not client_id or not client_secret:
            raise HTTPException(status_code=400, detail="Missing Google client credentials")
        token_payload = google_oauth.exchange_code_for_tokens(code, client_id, client_secret, redirect_uri)
        access_token = token_payload.get("access_token")
        refresh_token = token_payload.get("refresh_token")
        expires_in = int(token_payload.get("expires_in", 3600))
        scopes = token_payload.get("scope", "").split(" ") if token_payload.get("scope") else GOOGLE_SCOPES
        account_email = google_oauth.get_google_account_email(str(access_token)) if access_token else None
    else:
        raise HTTPException(status_code=400, detail="Microsoft OAuth not implemented")

    if not access_token:
        raise HTTPException(status_code=400, detail="Missing access token")

    access_enc = encrypt(access_token)
    refresh_enc = encrypt(refresh_token) if refresh_token else None
    expires_at = datetime.utcnow() + timedelta(seconds=expires_in)

    account = None
    if account_email:
        account = (
            session.query(models.OAuthAccount)
            .filter(
                models.OAuthAccount.user_id == resolved_user.id,
                models.OAuthAccount.provider == provider,
                models.OAuthAccount.account_email == account_email,
            )
            .first()
        )
    if not account:
        account = (
            session.query(models.OAuthAccount)
            .filter(
                models.OAuthAccount.user_id == resolved_user.id,
                models.OAuthAccount.provider == provider,
                models.OAuthAccount.account_email.is_(None),
            )
            .order_by(models.OAuthAccount.id.asc())
            .first()
        )
    if account:
        account.account_email = account_email or account.account_email
        account.access_token_enc = access_enc.ciphertext
        if refresh_enc:
            account.refresh_token_enc = refresh_enc.ciphertext
        account.scopes = scopes
        account.expires_at = expires_at
        session.add(account)
        return account

    account = models.OAuthAccount(
        provider=provider,
        user_id=resolved_user.id,
        account_email=account_email,
        access_token_enc=access_enc.ciphertext,
        refresh_token_enc=refresh_enc.ciphertext if refresh_enc else None,
        scopes=scopes,
        expires_at=expires_at,
    )
    session.add(account)
    session.flush()
    return account
