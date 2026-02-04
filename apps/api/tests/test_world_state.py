import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from app.main import app
from app.routers.world import get_world_aggregator
from libs.core.world import WorldStateAggregator


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "world@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "world@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _mock_aggregator() -> WorldStateAggregator:
    return WorldStateAggregator(
        calendar_gatherer=lambda session, user: [
            {
                "id": "evt-1",
                "title": "Daily Standup",
                "start": "2025-01-01T09:00:00Z",
                "end": "2025-01-01T09:30:00Z",
                "location": "HQ",
                "attendees": [],
            }
        ],
        location_gatherer=lambda session, user: {
            "lat": 37.77,
            "lon": -122.41,
            "accuracy": 10,
            "source": "gps",
            "updated_at": "2025-01-01T08:55:00Z",
        },
        tasks_gatherer=lambda session, user: [
            {"task_id": 1, "name": "Daily briefing", "status": "RUNNING", "started_at": None}
        ],
        smarthome_gatherer=lambda session, user: {
            "total_devices": 2,
            "active_devices": 1,
            "key_states": [{"name": "Lamp", "entity_id": "light.lamp", "state": "on"}],
        },
        comms_gatherer=lambda session, user: {
            "unread_important_emails": 2,
            "missed_calls": 1,
            "last_call_at": "2025-01-01T08:30:00Z",
        },
        market_gatherer=lambda session, user: {
            "watchlist": [{"symbol": "AAPL", "delta": 1.2}]
        },
    )


def test_world_state_latest_and_history():
    app.dependency_overrides[get_world_aggregator] = _mock_aggregator
    with TestClient(app) as client:
        headers = _auth_headers(client)
        latest = client.get("/world/state/latest", headers=headers)
        assert latest.status_code == 200
        payload = latest.json()
        assert payload["location"]["source"] == "gps"
        assert payload["next_events"][0]["title"] == "Daily Standup"
        assert payload["active_tasks"][0]["name"] == "Daily briefing"

        time_from = (datetime.utcnow() - timedelta(hours=1)).isoformat()
        time_to = (datetime.utcnow() + timedelta(hours=1)).isoformat()
        history = client.get(
            f"/world/state/history?from={time_from}&to={time_to}",
            headers=headers,
        )
        assert history.status_code == 200
        assert len(history.json()) >= 1
    app.dependency_overrides.pop(get_world_aggregator, None)


def test_world_config_patch():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.patch(
            "/world/config",
            headers=headers,
            json={"refresh_intervals": {"calendar": 600, "market": 1200}},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["refresh_intervals"]["calendar"] == 600
