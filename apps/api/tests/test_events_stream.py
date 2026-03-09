from __future__ import annotations

import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_events.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.deps import _hash_device_token
from app.event_bus import InMemoryRedisStream, event_bus
from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.security import hash_password


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _seed_device_token(raw_token: str) -> None:
    with get_session() as session:
        user = models.User(
            email="events-owner@example.com",
            hashed_password=hash_password("password"),
            role=models.UserRole.OWNER,
        )
        session.add(user)
        session.flush()
        device = models.Device(user_id=user.id, name="Events Device", device_type="phone")
        session.add(device)
        session.flush()
        token = models.DeviceToken(
            device_id=device.id,
            token_hash=_hash_device_token(raw_token),
            scopes=["events:read"],
        )
        session.add(token)


def test_events_stream_replays_from_last_event_id() -> None:
    _reset_db()
    raw_token = "device-token-events"
    _seed_device_token(raw_token)
    event_bus._redis = InMemoryRedisStream()
    first = event_bus.publish("alpha", {"value": 1})
    event_bus.publish("beta", {"value": 2})

    with TestClient(app) as client:
        with client.stream(
            "GET",
            "/events",
            headers={"X-Device-Token": raw_token, "Last-Event-ID": first.id},
        ) as response:
            assert response.status_code == 200
            event_type = None
            for line in response.iter_lines():
                line_bytes = line.encode("utf-8") if isinstance(line, str) else line
                if line_bytes.startswith(b"event:"):
                    event_type = line_bytes.split(b":", 1)[1].strip().decode()
                    break
            assert event_type == "beta"

