import os

TEST_DB_PATH = os.path.abspath("./test_conversations.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_conversations.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_conversation_consent_denied_blocks_capture():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_convo1@example.com")
    start = client.post("/conversations/start", json={"channel": "voice"}, headers=headers)
    session_id = start.json()["session_id"]

    deny = client.post(
        "/conversations/consent",
        json={"session_id": session_id, "granted": False, "given_by": "user", "channel": "voice"},
        headers=headers,
    )
    assert deny.status_code == 200
    assert deny.json()["status"] == "CONSENT_DENIED"

    with get_session() as session:
        record = (
            session.query(models.ConsentRecord)
            .filter(models.ConsentRecord.session_id == session_id)
            .first()
        )
        assert record is not None
        assert record.outcome == "denied"
        assert record.consent_text is None
        assert record.given_by is None
        assert record.scope is None

    segment = client.post(
        "/conversations/segment",
        json={"session_id": session_id, "t_start": 0.0, "t_end": 1.0, "text": "Hello"},
        headers=headers,
    )
    assert segment.status_code == 409


def test_conversation_capture_and_save():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_convo2@example.com")
    start = client.post("/conversations/start", json={"channel": "voice"}, headers=headers)
    session_id = start.json()["session_id"]

    grant = client.post(
        "/conversations/consent",
        json={"session_id": session_id, "granted": True, "given_by": "user", "channel": "voice"},
        headers=headers,
    )
    assert grant.status_code == 200
    assert grant.json()["status"] == "CAPTURING"

    segment = client.post(
        "/conversations/segment",
        json={"session_id": session_id, "t_start": 0.0, "t_end": 1.0, "text": "Hello"},
        headers=headers,
    )
    assert segment.status_code == 200

    stop = client.post("/conversations/stop", json={"session_id": session_id}, headers=headers)
    assert stop.status_code == 200
    assert stop.json()["status"] == "WRAP_UP"

    save = client.post(
        "/conversations/save",
        json={
            "session_id": session_id,
            "confirm": True,
            "summary_md": "Summary",
            "decisions": [],
            "action_items": [],
            "follow_ups": [],
            "entities": [],
            "confirm_entities": False,
        },
        headers=headers,
    )
    assert save.status_code == 200
    assert save.json()["status"] == "SAVE"


def test_buffer_persists_only_after_consent():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_convo3@example.com")
    start = client.post("/conversations/start", json={"channel": "voice"}, headers=headers)
    session_id = start.json()["session_id"]

    segment = client.post(
        "/conversations/segment",
        json={"session_id": session_id, "t_start": 0.0, "t_end": 1.0, "text": "Buffered"},
        headers=headers,
    )
    assert segment.status_code == 200

    with get_session() as session:
        count = (
            session.query(models.TranscriptSegment)
            .filter(models.TranscriptSegment.session_id == session_id)
            .count()
        )
        assert count == 0

    grant = client.post(
        "/conversations/consent",
        json={"session_id": session_id, "granted": True, "given_by": "user", "channel": "voice"},
        headers=headers,
    )
    assert grant.status_code == 200

    with get_session() as session:
        count = (
            session.query(models.TranscriptSegment)
            .filter(models.TranscriptSegment.session_id == session_id)
            .count()
        )
        assert count == 1

