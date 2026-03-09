import os

TEST_DB_PATH = os.path.abspath("./test_calendar.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_calendar.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.calendar import get_calendar_client


class FakeCalendarClient:
    def __init__(self):
        self.events = []
        self.updated = []

    def list(self, time_min, time_max):
        return self.events

    def create_event(self, title, start, end, location, attendees):
        event = {
            "id": "evt-1",
            "title": title,
            "start": start,
            "end": end,
            "location": location,
            "attendees": attendees,
        }
        self.events.append(type("Event", (), event))
        return type("Event", (), event)

    def update_event(self, event_id, changes):
        self.updated.append((event_id, changes))
        return type(
            "Event",
            (),
            {
                "id": event_id,
                "title": changes.get("summary", ""),
                "start": changes.get("start", {}).get("dateTime", ""),
                "end": changes.get("end", {}).get("dateTime", ""),
                "location": changes.get("location"),
                "attendees": [],
            },
        )


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "calendar@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "calendar@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_calendar_update_requires_confirmation():
    fake = FakeCalendarClient()
    app.dependency_overrides[get_calendar_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        create = client.post(
            "/calendar/events",
            headers=headers,
            json={
                "title": "Sync",
                "start": "2026-01-01T10:00:00Z",
                "end": "2026-01-01T10:30:00Z",
                "location": "Room",
                "attendees": ["a@example.com"],
            },
        )
        assert create.status_code == 200

        update = client.patch(
            "/calendar/events/evt-1",
            headers=headers,
            json={"changes": {"summary": "Updated"}},
        )
        assert update.status_code == 409
        token = update.json()["detail"]["confirmation_token"]

        confirmed = client.patch(
            "/calendar/events/evt-1",
            headers=headers,
            json={"changes": {"summary": "Updated"}, "confirmation_token": token},
        )
        assert confirmed.status_code == 200
    app.dependency_overrides.clear()


def test_calendar_propose_times_returns_options():
    fake = FakeCalendarClient()
    app.dependency_overrides[get_calendar_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/calendar/propose_times",
            headers=headers,
            json={
                "from": "2026-01-01T09:00:00Z",
                "to": "2026-01-07T17:00:00Z",
                "duration_minutes": 30,
                "preference": "morning",
                "max_options": 2,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert len(body["options"]) == 2
    app.dependency_overrides.clear()

