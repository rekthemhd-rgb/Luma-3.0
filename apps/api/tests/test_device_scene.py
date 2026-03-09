import os

TEST_DB_PATH = os.path.abspath("./test_device_scene.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_device_scene.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("DEVICE_DRIVER_DELAY_MS", "0")
os.environ.setdefault("DEVICE_DRIVER_ERROR_RATE", "0")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "scene@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "scene@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_device_action_requires_confirmation_for_lock():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        device = client.post(
            "/devices",
            headers=headers,
            json={
                "name": "Front Door",
                "capabilities": ["lock"],
                "state": {},
            },
        )
        device_id = device.json()["id"]

        denied = client.post(
            f"/devices/{device_id}/action",
            headers=headers,
            json={"capability": "lock", "state": {"locked": True}},
        )
        assert denied.status_code == 403

        allowed = client.post(
            f"/devices/{device_id}/action",
            headers=headers,
            json={"capability": "lock", "state": {"locked": True}, "confirmed": True},
        )
        assert allowed.status_code == 200


def test_scene_activation_requires_confirmation():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        client.post(
            "/devices",
            headers=headers,
            json={
                "name": "Living Room",
                "capabilities": ["light", "lock", "alarm"],
                "state": {},
            },
        )

        denied = client.post("/scenes/activate", headers=headers, json={"scene": "away_mode"})
        assert denied.status_code == 403

        allowed = client.post(
            "/scenes/activate",
            headers=headers,
            json={"scene": "away_mode", "confirmed": True},
        )
        assert allowed.status_code == 200

