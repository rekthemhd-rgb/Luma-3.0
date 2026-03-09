import os

TEST_DB_PATH = os.path.abspath("./test_vault_folders.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_vault_folders.db")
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


def _seed_asset(email: str) -> int:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == email).first()
        asset = models.FileAsset(
            sha256="vault-folder",
            original_path="/docs/contracts/client-a.pdf",
            stored_path="/vault/client-a.pdf",
            mime="application/pdf",
            size=4,
            owner_user_id=user.id,
        )
        session.add(asset)
        session.flush()
        session.add(
            models.AssetText(
                asset_id=asset.id,
                text="Client A contract.",
                language="en",
                extraction_method="test",
            )
        )
        return asset.id


def test_create_folder_and_list_assets():
    with TestClient(app) as client:
        email = "folders@example.com"
        headers = _auth_headers(client, email)
        _seed_asset(email)
        response = client.post(
            "/vault/folders",
            headers=headers,
            json={"name": "Contracts", "rule_json": {"contains_keywords": ["contract"]}},
        )
        assert response.status_code == 200
        folder_id = response.json()["id"]
        assets_res = client.get(f"/vault/folders/{folder_id}/assets", headers=headers)
        assert assets_res.status_code == 200
        assert assets_res.json()


def test_folder_rule_proposals():
    with TestClient(app) as client:
        email = "folders-proposals@example.com"
        headers = _auth_headers(client, email)
        _seed_asset(email)
        response = client.get("/vault/folders/proposals", headers=headers)
        assert response.status_code == 200

