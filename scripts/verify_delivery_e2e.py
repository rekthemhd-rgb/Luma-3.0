from __future__ import annotations

import json
import subprocess
from urllib.request import Request, urlopen


REPO = r"C:\Users\kutte\Projects\Jarvis"
DEVICE_TOKEN = "delivery-e2e-token"
API = "http://localhost:8000"


def run(cmd: list[str]) -> str:
    result = subprocess.run(cmd, cwd=REPO, check=True, capture_output=True, text=True)
    return (result.stdout or "").strip()


def http_json(method: str, path: str, headers: dict[str, str], payload: dict | None = None) -> object:
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers = {**headers, "Content-Type": "application/json"}
    req = Request(f"{API}{path}", headers=headers, method=method, data=data)
    with urlopen(req, timeout=20) as resp:  # noqa: S310
        body = resp.read()
        ctype = resp.headers.get("Content-Type", "")
    if "application/json" in ctype:
        return json.loads(body.decode("utf-8"))
    return body


def main() -> int:
    print("1) alembic upgrade head")
    run(["docker", "compose", "exec", "-T", "api", "alembic", "upgrade", "head"])

    print("2) seed deterministic user/device/file")
    seed_code = """
from datetime import datetime
from pathlib import Path
import hashlib
from libs.core.database import get_session
from libs.core import embedding, models

raw = "delivery-e2e-token"
path = Path("/tmp/delivery_e2e.txt")
path.write_text("delivery e2e preview download result card", encoding="utf-8")

with get_session() as s:
    u = s.get(models.User, 1)
    if u is None:
        u = models.User(
            id=1,
            email="kutterolfjonas@gmail.com",
            hashed_password="x",
            role=models.UserRole.OWNER,
            is_active=True,
        )
        s.add(u)
        s.flush()
    d = s.query(models.Device).filter(models.Device.name == "delivery-e2e-device").first()
    if d is None:
        d = models.Device(user_id=1, name="delivery-e2e-device", device_type="phone", state={})
        s.add(d)
        s.flush()
    state = d.state or {}
    state["delivery_capabilities"] = {
        "can_open_local_paths": False,
        "can_download_files": True,
        "can_render_hud_cards": True,
        "can_open_mail_deeplinks": True,
    }
    d.state = state
    s.add(d)
    th = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    t = s.query(models.DeviceToken).filter(models.DeviceToken.token_hash == th).first()
    if t is None:
        t = models.DeviceToken(device_id=d.id, token_hash=th, scopes=["events:read", "voice:write"])
    t.scopes = ["events:read", "voice:write"]
    s.add(t)
    a = s.query(models.FileAsset).filter(models.FileAsset.original_path == str(path), models.FileAsset.owner_user_id == 1).first()
    if a is None:
        a = models.FileAsset(
            sha256="delivery-e2e",
            original_path=str(path),
            stored_path=str(path),
            mime="text/plain",
            size=path.stat().st_size,
            created_at=datetime.utcnow(),
            modified_at=datetime.utcnow(),
            owner_user_id=1,
        )
        s.add(a)
        s.flush()
    txt = s.query(models.AssetText).filter(models.AssetText.asset_id == a.id).first()
    if txt is None:
        txt = models.AssetText(asset_id=a.id, text=path.read_text(encoding="utf-8"), language="en", extraction_method="seed")
    else:
        txt.text = path.read_text(encoding="utf-8")
    s.add(txt)
    emb = s.query(models.FileEmbedding).filter(models.FileEmbedding.asset_id == a.id).first()
    if emb is None:
        emb = models.FileEmbedding(asset_id=a.id, embedding_vector=embedding.embed_text(txt.text))
    else:
        emb.embedding_vector = embedding.embed_text(txt.text)
    s.add(emb)
    print(f"asset_id={a.id}")
"""
    out = run(["docker", "compose", "exec", "-T", "api", "python", "-c", seed_code])
    asset_id = None
    for line in out.splitlines():
        if line.startswith("asset_id="):
            asset_id = int(line.split("=", 1)[1].strip())
            break
    if not asset_id:
        raise RuntimeError("Failed to seed asset_id")

    headers = {"X-Device-Token": DEVICE_TOKEN}

    print("3) preview")
    preview = http_json("GET", f"/files/{asset_id}/preview", headers)
    if not isinstance(preview, dict) or "preview_text" not in preview:
        raise RuntimeError("Preview failed")

    print("4) download")
    download = http_json("GET", f"/files/{asset_id}/download", headers)
    if not isinstance(download, (bytes, bytearray)) or b"delivery e2e" not in download:
        raise RuntimeError("Download failed")

    print("5) simulate assistant query via resolver")
    resolved = http_json("POST", "/world/resolve_query", headers, {"query": "delivery e2e preview"})
    if not isinstance(resolved, dict) or not resolved.get("hits"):
        raise RuntimeError("Resolver failed")

    print("verify_delivery_e2e: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
