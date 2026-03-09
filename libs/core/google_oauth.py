from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import httpx
from fastapi import HTTPException, status

from .crypto import decrypt, encrypt
from . import models

GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


def exchange_code_for_tokens(
    code: str,
    client_id: str,
    client_secret: str,
    redirect_uri: str,
) -> dict[str, Any]:
    data = {
        "code": code,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    }
    response = httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=15)
    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google token exchange failed ({response.status_code})",
        )
    return response.json()


def refresh_access_token(
    refresh_token: str,
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    data = {
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token",
    }
    response = httpx.post(GOOGLE_TOKEN_URL, data=data, timeout=15)
    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Google token refresh failed ({response.status_code})",
        )
    return response.json()


def ensure_google_access_token(
    session,
    account: models.OAuthAccount,
    client_id: str,
    client_secret: str,
) -> str:
    if not account.access_token_enc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Google access token")

    now = datetime.utcnow()
    if account.expires_at and account.expires_at - now > timedelta(minutes=2):
        return decrypt(account.access_token_enc)

    if not account.refresh_token_enc:
        if account.expires_at and account.expires_at <= now:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Google token expired")
        return decrypt(account.access_token_enc)

    if not client_id or not client_secret:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Google client credentials")
    refresh_token = decrypt(account.refresh_token_enc)
    payload = refresh_access_token(refresh_token, client_id, client_secret)
    access_token = payload.get("access_token")
    if not access_token:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Google refresh returned no token")

    encrypted = encrypt(access_token)
    account.access_token_enc = encrypted.ciphertext
    account.expires_at = now + timedelta(seconds=int(payload.get("expires_in", 3600)))
    session.add(account)
    return access_token


def get_google_account_email(access_token: str) -> str | None:
    response = httpx.get(
        GMAIL_PROFILE_URL,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=10,
    )
    if response.status_code != 200:
        return None
    payload = response.json()
    email = payload.get("emailAddress")
    if not email:
        return None
    return str(email).strip().lower()
