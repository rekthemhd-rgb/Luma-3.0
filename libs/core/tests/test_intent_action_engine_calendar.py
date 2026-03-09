from __future__ import annotations

from pathlib import Path
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

TEST_DB_PATH = os.path.abspath("./test_intent_action_engine_calendar.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_intent_action_engine_calendar.db")

from libs.core import intent_action_engine, models
from libs.core.calendar_tools import CalendarEvent
from libs.core.database import Base


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'intent_action_calendar.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _create_user(session) -> models.User:
    user = models.User(email="intent-action-calendar@example.com", hashed_password="x", role=models.UserRole.OWNER)
    session.add(user)
    session.flush()
    return user


class _FakeCalendarClient:
    def list(self, _time_min: str, _time_max: str):
        return [
            CalendarEvent(
                id="evt-1",
                title="QBR",
                start="2026-03-09T09:00:00Z",
                end="2026-03-09T09:30:00Z",
                location=None,
                attendees=["nina@example.com"],
            )
        ]

    def create_event(self, title: str, start: str, end: str, location: str | None, attendees: list[str]):
        return CalendarEvent(
            id="evt-created",
            title=title,
            start=start,
            end=end,
            location=location,
            attendees=attendees,
        )


def test_execute_action_spec_calendar_unavailable_without_connector(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "calendar", "action": "list_events", "args": {}},
        )
        assert result["status"] == "unavailable"
    finally:
        session.close()


def test_execute_action_spec_calendar_list_and_create(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        monkeypatch.setattr(
            "libs.core.intent_action_engine._calendar_client_for_user",
            lambda *_args, **_kwargs: _FakeCalendarClient(),
        )

        listed = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "calendar", "action": "list_events", "args": {}},
        )
        assert listed["status"] == "ok"
        assert listed["result"]["count"] == 1
        assert listed["result"]["events"][0]["id"] == "evt-1"

        created = intent_action_engine.execute_action_spec(
            session,
            user,
            {
                "domain": "calendar",
                "action": "create_event",
                "args": {
                    "title": "Sync",
                    "start": "2026-03-10T10:00:00Z",
                    "end": "2026-03-10T10:30:00Z",
                    "attendees": ["max@example.com"],
                },
            },
        )
        assert created["status"] == "ok"
        assert created["result"]["id"] == "evt-created"
        assert created["result"]["title"] == "Sync"
    finally:
        session.close()
