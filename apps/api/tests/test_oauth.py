import base64
import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core.crypto import decrypt, encrypt


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "oauth@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "oauth@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_encrypt_roundtrip():
    key = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8")
    os.environ["ATLAS_MASTER_KEY"] = key
    result = encrypt("token-value")
    assert decrypt(result.ciphertext) == "token-value"


def test_connector_start_requires_client_id():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post("/connectors/google/start", headers=headers)
        assert response.status_code == 400
