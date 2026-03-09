import base64
import os
import uuid
from urllib.parse import parse_qs, urlparse

TEST_DB_PATH = os.path.abspath("./test_oauth.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_oauth.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.deps import _hash_device_token
from app.main import app
from libs.core import google_oauth
from libs.core.crypto import decrypt, encrypt
from libs.core.database import get_session
from libs.core import models


def _device_headers(client: TestClient) -> dict:
    suffix = uuid.uuid4().hex[:8]
    owner = client.post(
        "/setup/complete_step",
        json={
            "step": "create_owner",
            "owner_email": f"oauth-{suffix}@example.com",
            "owner_password": "secret",
        },
    )
    assert owner.status_code == 200
    pair = client.post(
        "/setup/complete_step",
        json={"step": "pair_device", "device_name": f"oauth-test-device-{suffix}", "device_type": "phone"},
    )
    assert pair.status_code == 200
    complete = client.post("/devices/pair/complete", json={"pairing_token": pair.json()["pairing_token"]})
    assert complete.status_code == 200
    token = complete.json()["device_token"]
    token_hash = _hash_device_token(token)
    with get_session() as session:
        record = session.query(models.DeviceToken).filter(models.DeviceToken.token_hash == token_hash).first()
        assert record is not None
        scopes = set(record.scopes or [])
        scopes.update({"connectors:read", "connectors:write"})
        record.scopes = sorted(scopes)
        session.add(record)
    return {"X-Device-Token": token}


def test_encrypt_roundtrip():
    key = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8")
    os.environ["JARVIS_MASTER_KEY"] = key
    result = encrypt("token-value")
    assert decrypt(result.ciphertext) == "token-value"


def test_connector_start_requires_client_id(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.setattr("app.routers.connectors.ensure_device_scopes", lambda *args, **kwargs: None)
    with TestClient(app) as client:
        headers = _device_headers(client)
        response = client.post("/connectors/google/start", headers=headers)
        assert response.status_code == 400


def test_google_callback_keeps_multiple_mailboxes(monkeypatch):
    monkeypatch.setattr("app.routers.connectors.ensure_device_scopes", lambda *args, **kwargs: None)
    os.environ["GOOGLE_CLIENT_ID"] = "client-id"
    os.environ["GOOGLE_CLIENT_SECRET"] = "client-secret"
    os.environ["GOOGLE_REDIRECT_URI"] = "http://localhost:8000/connectors/google/callback"
    token_payload = {
        "access_token": "access-token",
        "refresh_token": "refresh-token",
        "expires_in": 3600,
        "scope": "https://www.googleapis.com/auth/gmail.readonly",
    }
    monkeypatch.setattr(google_oauth, "exchange_code_for_tokens", lambda *args, **kwargs: token_payload)
    emails = iter(["owner.personal@example.com", "owner.business@example.com"])
    monkeypatch.setattr(google_oauth, "get_google_account_email", lambda _token: next(emails))

    with TestClient(app) as client:
        headers = _device_headers(client)
        start = client.post("/connectors/google/start", headers=headers)
        assert start.status_code == 200
        auth_url = start.json()["auth_url"]
        state = parse_qs(urlparse(auth_url).query)["state"][0]

        first = client.get("/connectors/google/callback", params={"code": "code-1", "state": state})
        second = client.get("/connectors/google/callback", params={"code": "code-2", "state": state})
        assert first.status_code == 200
        assert second.status_code == 200

        connectors = client.get("/connectors", headers=headers)
        assert connectors.status_code == 200
        google_accounts = [row for row in connectors.json() if row["provider"] == "google"]
        assert len(google_accounts) >= 2
        linked_emails = {row.get("account_email") for row in google_accounts}
        assert "owner.personal@example.com" in linked_emails
        assert "owner.business@example.com" in linked_emails

