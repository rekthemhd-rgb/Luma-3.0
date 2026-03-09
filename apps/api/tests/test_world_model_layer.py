import os
import time
import uuid
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_world_model_layer.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_world_model_layer.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import embedding, models
from libs.core.database import get_session


def _device_headers(client: TestClient) -> dict:
    owner_email = f"world-owner-{uuid.uuid4().hex[:8]}@example.com"
    owner = client.post(
        "/setup/complete_step",
        json={"step": "create_owner", "owner_email": owner_email, "owner_password": "owner-pass"},
    )
    assert owner.status_code == 200
    pair = client.post(
        "/setup/complete_step",
        json={"step": "pair_device", "device_name": f"world-device-{uuid.uuid4().hex[:8]}", "device_type": "phone"},
    )
    assert pair.status_code == 200
    pairing_token = pair.json()["pairing_token"]
    complete = client.post("/devices/pair/complete", json={"pairing_token": pairing_token})
    assert complete.status_code == 200
    token = complete.json()["device_token"]
    return {"X-Device-Token": token}


def _user_id_from_headers(client: TestClient, headers: dict) -> int:
    who = client.get("/whoami/device", headers=headers)
    assert who.status_code == 200
    return int(who.json()["user_id"])


def test_file_indexing_incremental(tmp_path):
    marker = uuid.uuid4().hex[:10]
    folder = tmp_path / "docs"
    folder.mkdir(parents=True, exist_ok=True)
    file_path = folder / f"budget_notes_{marker}.md"
    file_path.write_text(f"# Budget\nQuarterly project budget plan {marker}", encoding="utf-8")

    with TestClient(app) as client:
        headers = _device_headers(client)
        payload = {"roots": [str(folder)], "enable_ocr": False}
        first = client.post("/world/index/files", json=payload, headers=headers)
        assert first.status_code == 200
        assert first.json()["stats"]["indexed_new"] >= 1

        second = client.post("/world/index/files", json=payload, headers=headers)
        assert second.status_code == 200
        assert second.json()["stats"]["skipped"] >= 1

        time.sleep(0.01)
        file_path.write_text(f"# Budget\nUpdated quarterly budget plan with runway {marker}", encoding="utf-8")
        third = client.post("/world/index/files", json=payload, headers=headers)
        assert third.status_code == 200
        assert third.json()["stats"]["reindexed"] >= 1


def test_email_search_returns_imported_history(monkeypatch):
    message_id = f"msg-{uuid.uuid4().hex}"
    thread_id = f"thread-{uuid.uuid4().hex}"

    def _fake_index_email_history(session, user, limit=200):
        session.add(
            models.EmailHistory(
                user_id=user.id,
                message_id=message_id,
                thread_id=thread_id,
                subject="Quarterly Budget Review",
                from_email="finance@example.com",
                to_json=["owner@example.com"],
                received_at=datetime.utcnow().isoformat() + "Z",
                snippet="Please review the quarterly budget before Friday.",
                summary="Finance requests budget review.",
                entities_json=["finance@example.com", "Budget"],
                embedding_vector=embedding.embed_text("quarterly budget review finance"),
                created_at=datetime.utcnow(),
            )
        )
        return type("Stats", (), {"fetched": 1, "inserted": 1, "skipped": 0})()

    monkeypatch.setattr("app.routers.world.email_history.index_email_history", _fake_index_email_history)

    with TestClient(app) as client:
        headers = _device_headers(client)
        index_res = client.post("/world/index/email", json={"limit": 50}, headers=headers)
        assert index_res.status_code == 200
        search_res = client.get("/world/email/search?q=Budget", headers=headers)
        assert search_res.status_code == 200
        data = search_res.json()
        assert any(row["message_id"] == message_id for row in data)


def test_graph_creation_and_lookup():
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = _user_id_from_headers(client, headers)
        with get_session() as session:
            file_node = models.MemoryNode(
                user_id=user_id,
                category="file",
                title=f"Budget Doc {uuid.uuid4().hex[:6]}",
                content="Budget document for project alpha.",
                tags=["budget", "project"],
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            concept_node = models.MemoryNode(
                user_id=user_id,
                category="concept",
                title="Project Alpha",
                content="Primary project concept",
                tags=["project"],
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            session.add(file_node)
            session.add(concept_node)
            session.flush()
            session.add(
                models.MemoryLink(
                    user_id=user_id,
                    source_node_id=file_node.id,
                    target_node_id=concept_node.id,
                    relation="mentions",
                    created_at=datetime.utcnow(),
                )
            )
            file_title = file_node.title

        graph_res = client.get(f"/world/graph/entity/{file_title}", headers=headers)
        assert graph_res.status_code == 200
        payload = graph_res.json()
        assert len(payload["nodes"]) >= 2
        assert any(edge["relation"] == "mentions" for edge in payload["edges"])


def test_world_query_retrieval_basic_case():
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = _user_id_from_headers(client, headers)
        unique = uuid.uuid4().hex[:8]
        with get_session() as session:
            file_asset = models.FileAsset(
                sha256=f"sha-{unique}",
                original_path=f"/tmp/budget-{unique}.md",
                stored_path=f"/tmp/store-{unique}",
                mime="text/markdown",
                size=128,
                created_at=datetime.utcnow(),
                modified_at=datetime.utcnow(),
                owner_user_id=user_id,
            )
            session.add(file_asset)
            session.flush()
            session.add(
                models.FileEmbedding(
                    asset_id=file_asset.id,
                    embedding_vector=embedding.embed_text("budget meeting notes and action items"),
                    created_at=datetime.utcnow(),
                )
            )
            session.add(
                models.EmailHistory(
                    user_id=user_id,
                    message_id=f"msg-{unique}",
                    thread_id=f"thread-{unique}",
                    subject="Budget meeting agenda",
                    from_email="lead@example.com",
                    to_json=["owner@example.com"],
                    received_at=datetime.utcnow().isoformat() + "Z",
                    snippet="Agenda for budget meeting and priorities.",
                    summary="Agenda mail",
                    entities_json=["budget", "meeting"],
                    embedding_vector=embedding.embed_text("budget meeting agenda priorities"),
                    created_at=datetime.utcnow(),
                )
            )

        query_res = client.post("/world/query", json={"query": "budget meeting", "limit": 5}, headers=headers)
        assert query_res.status_code == 200
        payload = query_res.json()
        assert payload["files"]
        assert payload["emails"]
        assert any("budget" in row["path"].lower() for row in payload["files"])
        assert any("budget" in (row.get("subject") or "").lower() for row in payload["emails"])
