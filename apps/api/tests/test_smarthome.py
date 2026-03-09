import os

TEST_DB_PATH = os.path.abspath("./test_smarthome.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_smarthome.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers import smarthome as smarthome_router


class FakeHAClient:
    def __init__(self):
        self.calls = []

    def list_entities(self):
        return [
            type(
                "Entity",
                (),
                {"entity_id": "light.kitchen", "state": "off", "attributes": {"friendly_name": "Kitchen Light"}},
            )(),
            type("Entity", (), {"entity_id": "scene.dinner", "state": "scening", "attributes": {}})(),
        ]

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


def test_smarthome_entities_and_scene():
    fake = FakeHAClient()
    app.dependency_overrides[smarthome_router._get_ha_client_dep] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client, "ha@example.com")
        res = client.get("/smarthome/entities", headers=headers)
        assert res.status_code == 200
        assert res.json()[0]["entity_id"] == "light.kitchen"

        scenes = client.get("/smarthome/scenes", headers=headers)
        assert scenes.status_code == 200
        assert scenes.json()[0]["entity_id"] == "scene.dinner"

        trigger = client.post("/smarthome/scene", headers=headers, json={"entity_id": "scene.dinner"})
        assert trigger.status_code == 200
    app.dependency_overrides.clear()


def test_smarthome_critical_action_requires_approval():
    fake = FakeHAClient()
    app.dependency_overrides[smarthome_router._get_ha_client_dep] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client, "lock@example.com")
        action = client.post(
            "/smarthome/action",
            headers=headers,
            json={"entity_id": "lock.front_door", "domain": "lock", "service": "unlock"},
        )
        assert action.status_code == 200
        payload = action.json()
        assert payload["status"] == "pending_approval"
    app.dependency_overrides.clear()

