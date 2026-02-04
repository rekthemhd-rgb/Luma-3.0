from __future__ import annotations

import base64
import os
from datetime import datetime
from pathlib import Path

DEFAULT_OBJECT_STORE = "/data/object_store"


def _object_store_path() -> Path:
    return Path(os.getenv("VAULT_OBJECT_STORE_PATH", DEFAULT_OBJECT_STORE))


def snapshot_storage_path(session_id: int, ts: datetime, suffix: str = "jpg") -> Path:
    base_dir = _object_store_path() / "vision_snapshots" / str(session_id)
    base_dir.mkdir(parents=True, exist_ok=True)
    timestamp = ts.strftime("%Y%m%dT%H%M%S%f")
    return base_dir / f"snapshot_{timestamp}.{suffix}"


def decode_base64_image(image_base64: str) -> bytes:
    if "," in image_base64:
        _, image_base64 = image_base64.split(",", 1)
    return base64.b64decode(image_base64)


def write_snapshot(session_id: int, ts: datetime, image_base64: str) -> str:
    path = snapshot_storage_path(session_id, ts)
    image_bytes = decode_base64_image(image_base64)
    path.write_bytes(image_bytes)
    return str(path)


def delete_snapshot(path: str) -> None:
    snapshot_path = Path(path)
    if snapshot_path.exists():
        snapshot_path.unlink()
