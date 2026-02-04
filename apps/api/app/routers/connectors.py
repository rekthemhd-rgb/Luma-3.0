from __future__ import annotations

import os
from datetime import datetime, timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.crypto import encrypt
from libs.core.schemas import OAuthAccountRead

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/connectors", tags=["connectors"])

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/calendar.readonly",
]
MICROSOFT_SCOPES = ["https://graph.microsoft.com/Mail.Read", "https://graph.microsoft.com/Calendars.Read"]


@router.get("", response_model=list[OAuthAccountRead])
def list_connectors(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return session.query(models.OAuthAccount).filter(models.OAuthAccount.user_id == user.id).all()


@router.post("/{provider}/start")
def start_connector(provider: str, user: models.User = Depends(get_current_user)):
    if provider not in {"google", "microsoft"}:
        raise HTTPException(status_code=404, detail="Unknown provider")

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
        "state": f"user:{user.id}",
        "access_type": "offline",
        "prompt": "consent",
    }
    return {"auth_url": f"{auth_url}?{urlencode(params)}"}


@router.get("/{provider}/callback", response_model=OAuthAccountRead)
def callback_connector(
    provider: str,
    code: str = Query(...),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if provider not in {"google", "microsoft"}:
        raise HTTPException(status_code=404, detail="Unknown provider")

    access_token = f"{provider}_access_{code}"
    refresh_token = f"{provider}_refresh_{code}"
    access_enc = encrypt(access_token)
    refresh_enc = encrypt(refresh_token)
    scopes = GOOGLE_SCOPES if provider == "google" else MICROSOFT_SCOPES
    expires_at = datetime.utcnow() + timedelta(hours=1)

    account = models.OAuthAccount(
        provider=provider,
        user_id=user.id,
        access_token_enc=access_enc.ciphertext,
        refresh_token_enc=refresh_enc.ciphertext,
        scopes=scopes,
        expires_at=expires_at,
    )
    session.add(account)
    session.flush()
    return account
