from __future__ import annotations

import json
import subprocess
from urllib.request import Request, urlopen


REPO = r"C:\Users\kutte\Projects\Jarvis"
DEVICE_TOKEN = "retrieval-e2e-token"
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
        body = resp.read().decode("utf-8")
    return json.loads(body) if body else {}


def main() -> int:
    print("1) alembic upgrade head")
    run(["docker", "compose", "exec", "-T", "api", "alembic", "upgrade", "head"])

    print("2) seed deterministic user/device/files")
    seed_code = """
from datetime import datetime
import hashlib
from libs.core.database import get_session
from libs.core import embedding, models

raw = "retrieval-e2e-token"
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
    d = s.query(models.Device).filter(models.Device.name == "retrieval-e2e-device").first()
    if d is None:
        d = models.Device(user_id=1, name="retrieval-e2e-device", device_type="cli")
        s.add(d)
        s.flush()
    th = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    t = s.query(models.DeviceToken).filter(models.DeviceToken.token_hash == th).first()
    if t is None:
        t = models.DeviceToken(device_id=d.id, token_hash=th, scopes=["voice:write", "events:read"])
    t.scopes = ["voice:write", "events:read"]
    s.add(t)

    def add_asset(path: str, text: str):
        a = s.query(models.FileAsset).filter(models.FileAsset.original_path == path, models.FileAsset.owner_user_id == 1).first()
        if a is None:
            a = models.FileAsset(
                sha256=path.replace("/", "_"),
                original_path=path,
                stored_path=path,
                mime="application/pdf",
                size=321,
                created_at=datetime.utcnow(),
                modified_at=datetime.utcnow(),
                owner_user_id=1,
            )
            s.add(a)
            s.flush()
        e = s.query(models.FileEmbedding).filter(models.FileEmbedding.asset_id == a.id).first()
        if e is None:
            e = models.FileEmbedding(asset_id=a.id, embedding_vector=embedding.embed_text(text), created_at=datetime.utcnow())
        else:
            e.embedding_vector = embedding.embed_text(text)
        s.add(e)
        return a.id

    a = add_asset("/tmp/retrieval/a/project_notes.pdf", "project notes kickoff timeline")
    b = add_asset("/tmp/retrieval/b/project_notes.pdf", "project notes kickoff timeline")
    print(f"seed_refs=file:{a},file:{b}")
"""
    run(["docker", "compose", "exec", "-T", "worker", "python", "-c", seed_code])

    headers = {"X-Device-Token": DEVICE_TOKEN}
    print("3) query ambiguous")
    first = http_json("POST", "/world/resolve_query", headers, {"query": "project notes"})
    if not isinstance(first, dict) or not first.get("needs_disambiguation"):
        raise RuntimeError("Expected ambiguous resolution with options")
    options = first.get("options") or []
    if len(options) < 2:
        raise RuntimeError("Expected at least 2 disambiguation options")
    chosen_ref = str(options[1]["ref"])
    print(f"chosen_ref={chosen_ref}")

    print("4) send feedback and re-query")
    http_json("POST", "/world/resolve_feedback", headers, {"query": "project notes", "chosen_ref": chosen_ref})
    second = http_json("POST", "/world/resolve_query", headers, {"query": "project notes"})
    if not isinstance(second, dict) or not second.get("hits"):
        raise RuntimeError("Missing hits after feedback")
    top_ref = f"{second['hits'][0]['type']}:{second['hits'][0]['id']}"
    if top_ref != chosen_ref:
        raise RuntimeError(f"Ranking did not improve. top_ref={top_ref} chosen_ref={chosen_ref}")

    print("verify_retrieval_e2e: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
