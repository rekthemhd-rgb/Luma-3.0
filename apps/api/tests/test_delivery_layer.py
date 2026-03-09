import os
import uuid
from datetime import datetime
from pathlib import Path

TEST_DB_PATH = os.path.abspath("./test_delivery_layer.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_delivery_layer.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("EVENTS_STREAM_BACKEND", "memory")

from fastapi.testclient import TestClient

from app.event_bus import InMemoryRedisStream, event_bus
from app.main import app
from libs.core import embedding, models
from libs.core.database import get_session


def _device_headers(client: TestClient, device_type: str = "phone") -> dict:
    owner_email = f"delivery-owner-{uuid.uuid4().hex[:8]}@example.com"
    owner = client.post(
        "/setup/complete_step",
        json={"step": "create_owner", "owner_email": owner_email, "owner_password": "owner-pass"},
    )
    assert owner.status_code == 200
    pair = client.post(
        "/setup/complete_step",
        json={"step": "pair_device", "device_name": f"delivery-{uuid.uuid4().hex[:6]}", "device_type": device_type},
    )
    assert pair.status_code == 200
    complete = client.post("/devices/pair/complete", json={"pairing_token": pair.json()["pairing_token"]})
    assert complete.status_code == 200
    return {"X-Device-Token": complete.json()["device_token"]}


def _whoami(client: TestClient, headers: dict) -> dict:
    res = client.get("/whoami/device", headers=headers)
    assert res.status_code == 200
    return res.json()


def _seed_asset(user_id: int, path: Path, text: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    with get_session() as session:
        asset = models.FileAsset(
            sha256=f"sha-{uuid.uuid4().hex}",
            original_path=str(path),
            stored_path=str(path),
            mime="text/plain",
            size=len(text.encode("utf-8")),
            created_at=datetime.utcnow(),
            modified_at=datetime.utcnow(),
            owner_user_id=user_id,
        )
        session.add(asset)
        session.flush()
        session.add(
            models.AssetText(
                asset_id=asset.id,
                text=text,
                language="en",
                extraction_method="unit-test",
                created_at=datetime.utcnow(),
            )
        )
        session.add(
            models.FileEmbedding(
                asset_id=asset.id,
                embedding_vector=embedding.embed_text(text),
                created_at=datetime.utcnow(),
            )
        )
        return int(asset.id)


def test_preview_returns_content(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = int(_whoami(client, headers)["user_id"])
        asset_id = _seed_asset(user_id, tmp_path / "preview.txt", "Hello preview world")
        res = client.get(f"/files/{asset_id}/preview", headers=headers)
        assert res.status_code == 200
        assert "Hello preview world" in res.json()["preview_text"]


def test_download_streams_bytes(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = int(_whoami(client, headers)["user_id"])
        content = "Download me please"
        asset_id = _seed_asset(user_id, tmp_path / "download.txt", content)
        res = client.get(f"/files/{asset_id}/download", headers=headers)
        assert res.status_code == 200
        assert res.content.decode("utf-8") == content


def test_export_blocked_without_approval_when_overwrite(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = int(_whoami(client, headers)["user_id"])
        asset_id = _seed_asset(user_id, tmp_path / "export_source.txt", "data")
        target_dir = tmp_path / "exports"
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / "export_source.txt").write_text("already there", encoding="utf-8")
        res = client.post(
            f"/files/{asset_id}/export",
            headers=headers,
            json={"target_dir": str(target_dir), "overwrite": True},
        )
        assert res.status_code == 409
        detail = res.json().get("detail") or {}
        assert isinstance(detail, dict)
        assert isinstance(detail.get("approval_id"), int)
        assert detail.get("message") == "Approval required for export"


def test_device_capability_gates_open_path(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client, device_type="desktop")
        who = _whoami(client, headers)
        device_id = int(who["device_id"])
        set_caps = client.put(
            f"/devices/{device_id}/capabilities",
            headers=headers,
            json={"can_open_local_paths": False},
        )
        assert set_caps.status_code == 200
        open_target = tmp_path / "open_me.txt"
        open_target.write_text("x", encoding="utf-8")
        res = client.post("/files/open_path", headers=headers, json={"path": str(open_target)})
        assert res.status_code == 403


def test_result_cards_emitted_on_events_bus(tmp_path):
    event_bus._redis = InMemoryRedisStream()
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = int(_whoami(client, headers)["user_id"])
        _seed_asset(user_id, tmp_path / "result_card.txt", "delivery result card query text")
        res = client.post("/world/resolve_query", headers=headers, json={"query": "result card query"})
        assert res.status_code == 200
        events = event_bus.since("0-0")
        assert any(evt.event_type == "result_card" for evt in events)
