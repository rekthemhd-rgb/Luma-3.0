import os

TEST_DB_PATH = os.path.abspath("./test_assistant_query.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_assistant_query.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_search_data(email: str) -> None:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        task = models.Task(name="Onboarding checklist", description="Review onboarding steps")
        memory = models.MemoryItem(user_id=user.id, content="Onboarding checklist in vault", source="runbook")
        asset = models.FileAsset(
            sha256="abc",
            original_path="/docs/onboarding.pdf",
            stored_path="/vault/onboarding.pdf",
            mime="application/pdf",
            size=12,
            owner_user_id=user.id,
        )
        session.add_all([task, memory, asset])
        session.flush()
        session.add(
            models.AssetText(
                asset_id=asset.id,
                text="Onboarding checklist and next steps.",
                language="en",
                extraction_method="test",
            )
        )


def test_assistant_query_groups_results_and_best_match():
    with TestClient(app) as client:
        email = "search@example.com"
        headers = _auth_headers(client, email)
        _seed_search_data(email)
        response = client.post("/assistant/query", headers=headers, json={"text": "onboarding"})
        assert response.status_code == 200
        body = response.json()
        card_types = {card["card_type"] for card in body["cards"]}
        assert "search_results" in card_types
        assert "best_match" in card_types
        results_card = next(card for card in body["cards"] if card["card_type"] == "search_results")
        groups = {group["type"] for group in results_card["payload"]["groups"]}
        assert {"documents", "tasks", "memory"}.issubset(groups)


def test_assistant_query_export_creates_approval():
    with TestClient(app) as client:
        email = "export@example.com"
        headers = _auth_headers(client, email)
        _seed_search_data(email)
        response = client.post(
            "/assistant/query",
            headers=headers,
            json={"text": "exportiere die 1 besten Treffer für onboarding"},
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            approval = (
                session.query(models.ApprovalRequest)
                .filter(models.ApprovalRequest.user_id == user.id)
                .order_by(models.ApprovalRequest.created_at.desc())
                .first()
            )
            assert approval.action_type == "vault_export"


def test_assistant_query_folder_creates_approval():
    with TestClient(app) as client:
        email = "folder@example.com"
        headers = _auth_headers(client, email)
        _seed_search_data(email)
        response = client.post(
            "/assistant/query",
            headers=headers,
            json={"text": "pack das in Ordner Projekte für onboarding"},
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            approval = (
                session.query(models.ApprovalRequest)
                .filter(models.ApprovalRequest.user_id == user.id)
                .order_by(models.ApprovalRequest.created_at.desc())
                .first()
            )
            assert approval.action_type == "vault_folder"

