import os

TEST_DB_PATH = os.path.abspath("./test_world_state.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_world_state.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.main import app


def _device_headers(client: TestClient) -> dict:
    pairing = client.post("/pairing/start")
    code = pairing.json()["pairing_code"]
    reg = client.post(
        "/devices/register",
        json={"device_type": "phone", "name": "world-device", "pairing_code": code},
    )
    token = reg.json()["token"]
    return {"X-Device-Token": token}


def test_world_state_history():
    with TestClient(app) as client:
        headers = _device_headers(client)
        latest = client.get("/world/state/latest", headers=headers)
        assert latest.status_code == 200
        time_from = (datetime.utcnow() - timedelta(hours=1)).isoformat()
        time_to = (datetime.utcnow() + timedelta(hours=1)).isoformat()
        history = client.get(
            f"/world/state/history?from={time_from}&to={time_to}",
            headers=headers,
        )
        assert history.status_code == 200
        assert len(history.json()) >= 1


def test_world_config_patch():
    with TestClient(app) as client:
        headers = _device_headers(client)
        response = client.patch(
            "/world/config",
            headers=headers,
            json={"refresh_intervals": {"calendar": 600, "market": 1200}},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["refresh_intervals"]["calendar"] == 600
