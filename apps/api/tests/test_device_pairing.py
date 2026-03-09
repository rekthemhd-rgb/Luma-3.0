import os

TEST_DB_PATH = os.path.abspath("./test_device_pairing.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_device_pairing.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("JARVIS_MASTER_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")

from fastapi.testclient import TestClient

from app.main import app


def _create_owner(client: TestClient, email: str) -> str:
    payload = {"email": email, "password": "owner-pass", "role": "OWNER"}
    client.post("/auth/register", json=payload)
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    return response.json()["access_token"]


def test_device_pairing_flow_returns_device_token() -> None:
    client = TestClient(app)
    access_token = _create_owner(client, "pairing-owner@example.com")
    register = client.post(
        "/devices/register",
        json={"device_type": "phone", "name": "Jarvis Remote"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert register.status_code == 201
    original_token = register.json()["token"]

    start = client.post(
        "/devices/pair/start",
        json={"device_token": original_token},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert start.status_code == 200
    start_payload = start.json()
    pairing_token = start_payload["pairing_token"]
    assert start_payload["short_code"]
    assert start_payload["qr_payload"] == f"jarvis-pair:{pairing_token}"

    complete = client.post("/devices/pair/complete", json={"pairing_token": pairing_token})
    assert complete.status_code == 200
    assert complete.json()["device_token"] == original_token

    repeat = client.post("/devices/pair/complete", json={"pairing_token": pairing_token})
    assert repeat.status_code == 400

