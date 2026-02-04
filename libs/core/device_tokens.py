from __future__ import annotations

import hashlib
import secrets
from datetime import datetime

from sqlalchemy.orm import Session

from . import models, vault


def create_device_token(session: Session, device_id: int, scopes: list[str]) -> tuple[str, models.DeviceToken]:
    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    secret = vault.store_secret(raw_token)
    record = models.DeviceToken(
        device_id=device_id,
        token_hash=token_hash,
        token_enc=secret.ciphertext,
        token_key_version=secret.key_version,
        scopes=scopes,
        created_at=datetime.utcnow(),
    )
    session.add(record)
    session.flush()
    return raw_token, record
