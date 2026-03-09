from __future__ import annotations

from fastapi import APIRouter, Depends
import os
from sqlalchemy.orm import Session

from libs.core import models
from ..deps import get_db, get_device_token

router = APIRouter(prefix="/whoami", tags=["whoami"])


@router.get("/device")
def whoami_device(
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(get_device_token),
) -> dict:
    device = session.get(models.Device, device_token.device_id)
    server_version = os.getenv("JARVIS_VERSION", "dev")
    build_hash = os.getenv("BUILD_HASH", "dev")
    return {
        "device_id": device.id if device else device_token.device_id,
        "device_type": device.device_type if device else None,
        "device_name": device.name if device else None,
        "user_id": device.user_id if device else None,
        "scopes": device_token.scopes or [],
        "server_version": server_version,
        "build_hash": build_hash,
    }
