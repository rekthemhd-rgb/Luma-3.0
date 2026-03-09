import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_proactive_planning.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_proactive_planning.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from libs.core.calendar_tools import CalendarEvent
from libs.core.maps import RouteEstimate, RouteDetails
from libs.core.proactive import compute_leave_alert


class FakeMapsProvider:
    def eta(self, origin: str, destination: str, mode: str, depart_at: datetime) -> RouteEstimate:
        return RouteEstimate(duration_minutes=20, distance_km=5.0, summary="Test ETA")

    def route(self, origin: str, destination: str, mode: str) -> RouteDetails:
        return RouteDetails(duration_minutes=20, distance_km=5.0, summary="Fastest route", steps=["Step 1", "Step 2"])


def test_compute_leave_alert_deterministic():
    now = datetime(2025, 1, 1, 9, 0, 0)
    event_start = now + timedelta(hours=2)
    event = CalendarEvent(
        id="evt-1",
        title="Client Meeting",
        start=event_start.isoformat(),
        end=(event_start + timedelta(hours=1)).isoformat(),
        location="1 Market St, SF",
        attendees=[],
    )
    alert = compute_leave_alert(
        event=event,
        provider=FakeMapsProvider(),
        origin="37.77,-122.42",
        mode="walk",
        buffer_minutes=10,
        now=now,
        checkpoints=[60, 30, 15],
    )
    assert alert.eta_minutes == 20
    assert alert.buffer_minutes == 10
    assert alert.leave_time == event_start - timedelta(minutes=30)

