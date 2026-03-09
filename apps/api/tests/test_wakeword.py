import base64
import os
from datetime import datetime, timedelta

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_wakeword.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _register_device(client: TestClient, headers: dict[str, str]) -> str:
    response = client.post(
        "/devices/register",
        headers=headers,
        json={"device_type": "phone", "name": "Jarvis Remote"},
    )
    assert response.status_code == 201
    return response.json()["token"]


def _create_session(client: TestClient, headers: dict[str, str]) -> int:
    response = client.post("/sessions", headers=headers, json={"type": "voice"})
    assert response.status_code == 200
    return response.json()["id"]


def test_wake_window_enforcement() -> None:
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "wakeword-owner@example.com")
    device_token = _register_device(client, headers)
    session_id = _create_session(client, headers)
    combined_headers = {**headers, "X-Device-Token": device_token}

    wake = client.post("/assistant/wake", headers=combined_headers, json={"session_id": session_id})
    assert wake.status_code == 200

    allowed = client.post(
        "/assistant/command",
        headers=combined_headers,
        json={"session_id": session_id, "text": "hello", "channel": "voice"},
    )
    assert allowed.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "wakeword-owner@example.com").first()
        assert user is not None
        window = (
            session.query(models.WakewordWindow)
            .filter(models.WakewordWindow.user_id == user.id)
            .order_by(models.WakewordWindow.wake_at.desc())
            .first()
        )
        assert window is not None
        window.expires_at = datetime.utcnow() - timedelta(seconds=1)
        window.status = models.WakewordWindowStatus.OPEN
        session.add(window)

    denied = client.post(
        "/assistant/command",
        headers=combined_headers,
        json={"session_id": session_id, "text": "hello", "channel": "voice"},
    )
    assert denied.status_code == 428

    bypass = client.post(
        "/assistant/command",
        headers=combined_headers,
        json={
            "session_id": session_id,
            "text": "hello",
            "channel": "voice",
            "push_to_talk": True,
        },
    )
    assert bypass.status_code == 200


def test_wakeword_diagnostics_counters() -> None:
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "wakeword-diag@example.com")
    device_token = _register_device(client, headers)
    session_id = _create_session(client, headers)
    combined_headers = {**headers, "X-Device-Token": device_token}

    wake = client.post("/assistant/wake", headers=combined_headers, json={"session_id": session_id})
    assert wake.status_code == 200

    cancel = client.post("/assistant/cancel", headers=combined_headers, json={"session_id": session_id})
    assert cancel.status_code == 200
    assert cancel.json()["canceled"] is True

    wake = client.post("/assistant/wake", headers=combined_headers, json={"session_id": session_id})
    assert wake.status_code == 200

    command = client.post(
        "/assistant/command",
        headers=combined_headers,
        json={"session_id": session_id, "text": "hello", "channel": "voice"},
    )
    assert command.status_code == 200

    wake = client.post("/assistant/wake", headers=combined_headers, json={"session_id": session_id})
    assert wake.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "wakeword-diag@example.com").first()
        assert user is not None
        window = (
            session.query(models.WakewordWindow)
            .filter(models.WakewordWindow.user_id == user.id)
            .order_by(models.WakewordWindow.wake_at.desc())
            .first()
        )
        assert window is not None
        window.expires_at = datetime.utcnow() - timedelta(seconds=1)
        window.status = models.WakewordWindowStatus.OPEN
        session.add(window)

    diagnostics = client.get("/diagnostics", headers=headers)
    assert diagnostics.status_code == 200
    payload = diagnostics.json()["wakeword"]
    assert payload["window_seconds"] == 15
    device_stats = payload["devices"][0]
    assert device_stats["wake_events"] == 3
    assert device_stats["false_positives"] == 1
    assert device_stats["misses"] == 1
    assert device_stats["average_latency_ms"] is not None

