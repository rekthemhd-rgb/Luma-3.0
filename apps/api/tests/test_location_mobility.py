import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_location_mobility.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_location_mobility.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core.mobility import plan_departure
from libs.core.maps import RouteEstimate


class FakeMapsProvider:
    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        return RouteEstimate(duration_minutes=15, distance_km=3.2, summary="Test ETA")

    def route(self, origin: str, destination: str, mode: str):
        raise AssertionError("route should not be called in this test")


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


def test_location_update_and_current():
    with TestClient(app) as client:
        headers = _auth_headers(client, "loc@example.com")
        update = client.post(
            "/location/update",
            headers=headers,
            json={"lat": 37.77, "lon": -122.42, "accuracy": 12.5, "source": "gps"},
        )
        assert update.status_code == 200
        assert update.json()["source"] == "gps"

        current = client.get("/location/current", headers=headers)
        assert current.status_code == 200
        payload = current.json()
        assert payload["lat"] == 37.77
        assert payload["lon"] == -122.42


def test_plan_departure_with_buffer():
    provider = FakeMapsProvider()
    depart_at = datetime.utcnow()
    plan = plan_departure(
        provider,
        origin="Origin",
        destination="Destination",
        mode="walk",
        depart_at=depart_at,
        buffer_minutes=5,
    )
    assert plan.eta_minutes == 15
    assert plan.buffer_minutes == 5
    assert plan.leave_at == depart_at - timedelta(minutes=20)

