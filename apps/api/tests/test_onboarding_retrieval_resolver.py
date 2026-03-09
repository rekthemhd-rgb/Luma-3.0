import os
import uuid
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_onboarding_retrieval_resolver.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_onboarding_retrieval_resolver.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import embedding, models
from libs.core.database import get_session


def _device_headers(client: TestClient) -> dict:
    owner_email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    owner = client.post(
        "/setup/complete_step",
        json={"step": "create_owner", "owner_email": owner_email, "owner_password": "owner-pass"},
    )
    assert owner.status_code == 200
    pair = client.post(
        "/setup/complete_step",
        json={"step": "pair_device", "device_name": f"dev-{uuid.uuid4().hex[:6]}", "device_type": "phone"},
    )
    assert pair.status_code == 200
    pairing_token = pair.json()["pairing_token"]
    complete = client.post("/devices/pair/complete", json={"pairing_token": pairing_token})
    assert complete.status_code == 200
    token = complete.json()["device_token"]
    return {"X-Device-Token": token}


def _user_id(client: TestClient, headers: dict) -> int:
    who = client.get("/whoami/device", headers=headers)
    assert who.status_code == 200
    return int(who.json()["user_id"])


def _seed_file(user_id: int, path: str, text: str) -> int:
    with get_session() as session:
        asset = models.FileAsset(
            sha256=f"sha-{uuid.uuid4().hex}",
            original_path=path,
            stored_path=path,
            mime="application/pdf",
            size=123,
            created_at=datetime.utcnow(),
            modified_at=datetime.utcnow(),
            owner_user_id=user_id,
        )
        session.add(asset)
        session.flush()
        session.add(
            models.FileEmbedding(
                asset_id=asset.id,
                embedding_vector=embedding.embed_text(text),
                created_at=datetime.utcnow(),
            )
        )
        return int(asset.id)


def test_onboarding_stores_roots(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client)
        root = tmp_path / "docs"
        root.mkdir(parents=True, exist_ok=True)
        res = client.post("/setup/onboarding/files", json={"roots": [str(root)]}, headers=headers)
        assert res.status_code == 200

        status = client.get("/setup/onboarding", headers=headers)
        assert status.status_code == 200
        roots = status.json()["steps"]["files"]["roots"]
        assert str(root) in roots


def test_index_job_created_and_progress_updates(tmp_path):
    with TestClient(app) as client:
        headers = _device_headers(client)
        root = tmp_path / "sync"
        root.mkdir(parents=True, exist_ok=True)
        (root / "alpha.txt").write_text("alpha", encoding="utf-8")
        conf = client.post("/setup/onboarding/files", json={"roots": [str(root)]}, headers=headers)
        assert conf.status_code == 200

        run = client.post("/setup/onboarding/files/run_index", headers=headers)
        assert run.status_code == 200
        job_id = run.json()["job_id"]

        job = client.get(f"/world/index/jobs/{job_id}", headers=headers)
        assert job.status_code == 200
        payload = job.json()
        assert payload["status"] in {"queued", "running", "completed"}
        assert payload["status"] != "failed"
        assert "state" in payload["progress_json"]
        assert isinstance(payload["progress_json"].get("percent", 0), int)


def test_resolver_returns_disambiguation_on_ambiguity():
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = _user_id(client, headers)
        _seed_file(user_id, "/tmp/finance/report_q1.pdf", "finance report for Q1 and growth")
        _seed_file(user_id, "/tmp/sales/report_q1.pdf", "sales report for Q1 and growth")

        res = client.post("/world/resolve_query", json={"query": "report q1"}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["needs_disambiguation"] is True
        assert len(body["options"]) >= 2


def test_resolver_returns_direct_hit_on_strong_match():
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = _user_id(client, headers)
        _seed_file(user_id, "/tmp/random/other.pdf", "generic unrelated notes")
        _seed_file(user_id, "/tmp/contracts/MASTER_SERVICE_AGREEMENT_2026.pdf", "master service agreement legal contract 2026")

        res = client.post("/world/resolve_query", json={"query": "master_service_agreement_2026"}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["hits"][0]["title"].lower().startswith("master_service_agreement_2026")


def test_feedback_improves_ranking():
    with TestClient(app) as client:
        headers = _device_headers(client)
        user_id = _user_id(client, headers)
        file_a = _seed_file(user_id, "/tmp/client_a/offer.pdf", "offer contract draft version")
        file_b = _seed_file(user_id, "/tmp/client_b/offer.pdf", "offer contract draft version")

        before = client.post("/world/resolve_query", json={"query": "offer.pdf"}, headers=headers)
        assert before.status_code == 200
        before_hits = before.json().get("hits") or []
        assert len(before_hits) >= 1

        feedback = client.post(
            "/world/resolve_feedback",
            json={"query": "offer.pdf", "chosen_ref": f"file:{file_b}"},
            headers=headers,
        )
        assert feedback.status_code == 200

        after = client.post("/world/resolve_query", json={"query": "offer.pdf"}, headers=headers)
        assert after.status_code == 200
        top_id = int(after.json()["hits"][0]["id"])
        assert top_id == file_b
        assert top_id != file_a
