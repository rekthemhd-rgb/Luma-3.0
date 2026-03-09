import os

TEST_DB_PATH = os.path.abspath("./test_firetv.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_firetv.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers import smarthome as smarthome_router


class FakeHAClient:
    def __init__(self):
        self.calls = []

    def call_service(self, domain, service, payload):
        self.calls.append((domain, service, payload))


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


def test_firetv_power_off():
    fake = FakeHAClient()
    app.dependency_overrides[smarthome_router._get_ha_client_dep] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client, "firetv@example.com")
        response = client.post(
            "/smarthome/firetv",
            headers=headers,
            json={"command": "power_off", "entity_id": "media_player.fire_tv"},
        )
        assert response.status_code == 200
        assert fake.calls[0][0] == "media_player"
        assert fake.calls[0][1] == "turn_off"
    app.dependency_overrides.clear()


def test_firetv_movie_night_scene():
    fake = FakeHAClient()
    app.dependency_overrides[smarthome_router._get_ha_client_dep] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client, "movie@example.com")
        response = client.post(
            "/smarthome/firetv",
            headers=headers,
            json={
                "command": "movie_night",
                "entity_id": "media_player.fire_tv",
                "parameters": {"scene_entity_id": "scene.movie_night", "app": "netflix"},
            },
        )
        assert response.status_code == 200
        assert fake.calls[0][0] == "scene"
        assert fake.calls[0][1] == "turn_on"
        assert fake.calls[1][1] == "turn_on"
        assert fake.calls[2][1] == "select_source"
    app.dependency_overrides.clear()

