import os

TEST_DB_PATH = os.path.abspath("./test_voice_schedule.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_voice_schedule.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.calendar import get_calendar_client_optional


class FakeCalendarClient:
    def __init__(self):
        self.events = []
        self.created = []

    def list(self, time_min, time_max):
        return self.events

    def create_event(self, title, start, end, location, attendees):
        self.created.append((title, start, end, attendees))
        return type(
            "Event",
            (),
            {
                "id": "evt-1",
                "title": title,
                "start": start,
                "end": end,
                "location": location,
                "attendees": attendees,
            },
        )

    def update_event(self, event_id, changes):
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
        json={"email": "voice@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "voice@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_voice_schedule_creates_cards_and_approval():
    fake = FakeCalendarClient()
    app.dependency_overrides[get_calendar_client_optional] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        session = client.post("/sessions", headers=headers, json={"type": "voice"})
        assert session.status_code == 200
        session_id = session.json()["id"]

        response = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "session_id": session_id,
                "text": "Jarvis, schlage Max drei Optionen vor, bevorzugt Vormittag.",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert body["cards"]
        assert body["cards"][0]["card_type"] == "meeting_proposals"

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert len(approvals.json()) == 1
    app.dependency_overrides.clear()

