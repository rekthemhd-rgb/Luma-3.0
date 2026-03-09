import os
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_navigation.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_navigation.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers import nav as nav_router
from libs.core.maps import RouteDetails, RouteEstimate


class FakeMapsProvider:
    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        return RouteEstimate(duration_minutes=12, distance_km=2.0, summary="ETA")

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        return RouteDetails(duration_minutes=12, distance_km=2.0, summary="Route", steps=["Turn left"])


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


def test_nav_start_and_current():
    app.dependency_overrides[nav_router._get_maps_provider] = lambda: FakeMapsProvider()
    with TestClient(app) as client:
        headers = _auth_headers(client, "nav@example.com")
        location = client.post(
            "/location/update",
            headers=headers,
            json={"lat": 37.77, "lon": -122.42, "accuracy": 5.0, "source": "gps"},
        )
        assert location.status_code == 200

        start = client.post("/nav/start", headers=headers, json={"destination": "1 Market St, SF"})
        assert start.status_code == 200
        payload = start.json()
        assert payload["status"] == "active"
        assert payload["eta_minutes"] == 12

        current = client.get("/nav/current", headers=headers)
        assert current.status_code == 200
        assert current.json()["destination"] == "1 Market St, SF"
    app.dependency_overrides.clear()

