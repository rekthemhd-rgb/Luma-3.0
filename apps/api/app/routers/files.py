from __future__ import annotations

import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from libs.core import approvals, models

from ..deps import get_db, require_device_scopes
from ..event_bus import event_bus
from .hud import create_hud_card

router = APIRouter(prefix="/files", tags=["files"])


def _resolve_user_and_device(
    session: Session,
    device_token: models.DeviceToken,
) -> tuple[models.User, models.Device]:
    device = session.get(models.Device, device_token.device_id)
    if not device or not device.user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device not assigned")
    user = session.get(models.User, device.user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    return user, device


def _delivery_caps(device: models.Device) -> dict:
    state = device.state or {}
    caps = state.get("delivery_capabilities")
    return caps if isinstance(caps, dict) else {}


def _asset_for_user(session: Session, user_id: int, asset_id: int) -> models.FileAsset:
    asset = session.get(models.FileAsset, asset_id)
    if not asset or asset.owner_user_id != user_id:
        raise HTTPException(status_code=404, detail="Asset not found")
    return asset


def _existing_file_for_asset(asset: models.FileAsset) -> Path:
    candidates = [asset.stored_path, asset.original_path]
    for value in candidates:
        if not value:
            continue
        path = Path(value).expanduser()
        if path.exists() and path.is_file():
            return path
    raise HTTPException(status_code=404, detail="File content not available")


def _is_sensitive_path(path: Path) -> bool:
    lowered = str(path).lower()
    markers = ["\\windows\\", "\\system32\\", "/etc/", "/root/", "/proc/", "/var/lib/"]
    return any(marker in lowered for marker in markers)


def _allowed_roots() -> list[Path]:
    raw = os.getenv("FILES_OPEN_ALLOWLIST_ROOTS", "/data;/tmp;C:\\Users\\kutte")
    roots: list[Path] = []
    for item in raw.replace(",", ";").split(";"):
        cleaned = item.strip()
        if not cleaned:
            continue
        roots.append(Path(cleaned).expanduser().resolve())
    return roots


@router.get("/{asset_id}/preview")
def preview_file(
    asset_id: int,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("events:read")),
):
    user, _device = _resolve_user_and_device(session, device_token)
    asset = _asset_for_user(session, user.id, asset_id)
    text = (
        session.query(models.AssetText)
        .filter(models.AssetText.asset_id == asset.id)
        .order_by(models.AssetText.created_at.desc())
        .first()
    )
    if text and text.text:
        preview = text.text[:1800]
        return {"asset_id": asset.id, "preview_text": preview, "source": "asset_text"}
    file_path = _existing_file_for_asset(asset)
    suffix = file_path.suffix.lower()
    if suffix in {".txt", ".md", ".csv", ".json", ".log"}:
        preview = file_path.read_text(encoding="utf-8", errors="ignore")[:1800]
        return {"asset_id": asset.id, "preview_text": preview, "source": "raw_file"}
    return {"asset_id": asset.id, "preview_text": "Preview unavailable for this file type.", "source": "fallback"}


@router.get("/{asset_id}/download")
def download_file(
    asset_id: int,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("events:read")),
):
    user, device = _resolve_user_and_device(session, device_token)
    caps = _delivery_caps(device)
    if caps and not bool(caps.get("can_download_files", False)):
        raise HTTPException(status_code=403, detail="Device cannot download files")
    asset = _asset_for_user(session, user.id, asset_id)
    file_path = _existing_file_for_asset(asset)
    return FileResponse(path=str(file_path), filename=Path(asset.original_path).name)


@router.post("/{asset_id}/export")
def export_file(
    asset_id: int,
    payload: dict,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("events:read")),
):
    user, _device = _resolve_user_and_device(session, device_token)
    asset = _asset_for_user(session, user.id, asset_id)
    target_dir = str((payload or {}).get("target_dir") or "").strip()
    overwrite = bool((payload or {}).get("overwrite"))
    if not target_dir:
        raise HTTPException(status_code=400, detail="target_dir required")
    src = _existing_file_for_asset(asset).resolve()
    dst_dir = Path(target_dir).expanduser().resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / Path(asset.original_path).name
    requires_approval = overwrite or _is_sensitive_path(dst_dir) or _is_sensitive_path(src)
    if requires_approval:
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_type="files_export",
            action_payload_json=approvals.redact_payload(
                {"asset_id": asset.id, "source_path": str(src), "target_path": str(dst), "overwrite": overwrite}
            ),
            summary_md=f"Export file {asset.id} to {dst}",
        )
        session.add(approval)
        session.flush()
        raise HTTPException(
            status_code=409,
            detail={"approval_id": approval.id, "message": "Approval required for export"},
        )
    if dst.exists() and not overwrite:
        raise HTTPException(status_code=409, detail="Target already exists")
    shutil.copy2(src, dst)
    return {"status": "ok", "asset_id": asset.id, "target_path": str(dst)}


@router.post("/open_path")
def open_path(
    payload: dict,
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("events:read")),
):
    user, device = _resolve_user_and_device(session, device_token)
    if (device.device_type or "").lower() != "desktop":
        raise HTTPException(status_code=403, detail="open_path is desktop-only")
    caps = _delivery_caps(device)
    if not bool(caps.get("can_open_local_paths", False)):
        raise HTTPException(status_code=403, detail="Device cannot open local paths")
    raw_path = str((payload or {}).get("path") or "").strip()
    if not raw_path:
        raise HTTPException(status_code=400, detail="path required")
    target = Path(raw_path).expanduser().resolve()
    allowed = any(str(target).startswith(str(root)) for root in _allowed_roots())
    if not allowed:
        raise HTTPException(status_code=403, detail="Path not in allowlist")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Path not found")
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif os.name == "posix":
            subprocess.Popen(["xdg-open", str(target)])
        else:
            raise RuntimeError("Unsupported OS open action")
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    create_hud_card(
        session,
        user.id,
        "risk_notice",
        {"message": "Tier1 action executed", "domain": "files", "action": "open_path", "path": str(target)},
        priority=65,
    )
    event_bus.publish("risk_notice", {"user_id": user.id, "tier": 1, "domain": "files", "action": "open_path"})
    return {"status": "ok", "path": str(target), "tier": 1}
