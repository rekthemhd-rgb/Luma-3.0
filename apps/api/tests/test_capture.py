import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_capture.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from apps.api.app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_capture_persists_only_on_explicit_request():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_capture@example.com")

    segment = client.post("/capture/segment", headers=headers, json={"text": "Note about the project."})
    assert segment.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_capture@example.com").first()
        summary_count = (
            session.query(models.ConversationSummary)
            .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        segment_count = (
            session.query(models.TranscriptSegment)
            .join(models.ConversationSession, models.TranscriptSegment.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        assert summary_count == 0
        assert segment_count == 1

    persist = client.post("/capture/persist", headers=headers, json={"mode": "summary"})
    assert persist.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_capture@example.com").first()
        summary_count = (
            session.query(models.ConversationSummary)
            .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        segment_count = (
            session.query(models.TranscriptSegment)
            .join(models.ConversationSession, models.TranscriptSegment.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        summary = (
            session.query(models.ConversationSummary)
            .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .first()
        )
        segment_ids = sorted(
            segment.id
            for segment in session.query(models.TranscriptSegment)
            .join(models.ConversationSession, models.TranscriptSegment.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .all()
        )
        assert summary_count == 1
        assert segment_count == 1
        assert summary is not None
        assert sorted(summary.segment_ids_json) == segment_ids


def test_capture_requires_confirmation_for_multi_speaker():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_capture_multi@example.com")

    client.post("/capture/segment", headers=headers, json={"text": "Speaker 1: Hello."})
    client.post("/capture/segment", headers=headers, json={"text": "Speaker 2: Hi."})

    response = client.post(
        "/assistant/command",
        headers=headers,
        json={"text": "Jarvis, speichern", "channel": "voice", "push_to_talk": True},
    )
    assert response.status_code == 200
    assert "best" in response.json()["text"].lower() or "confirm" in response.json()["text"].lower()

    confirm = client.post(
        "/assistant/command",
        headers=headers,
        json={"text": "Jarvis, bestätigen", "channel": "voice", "push_to_talk": True},
    )
    assert confirm.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_capture_multi@example.com").first()
        summary_count = (
            session.query(models.ConversationSummary)
            .join(models.ConversationSession, models.ConversationSummary.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        assert summary_count == 1


def test_capture_wipe_clears_buffer():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_capture_wipe@example.com")

    client.post("/capture/segment", headers=headers, json={"text": "Draft note."})
    wipe = client.post("/capture/wipe", headers=headers)
    assert wipe.status_code == 200

    status = client.get("/capture/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["buffer_entries"] == 0

    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_capture_wipe@example.com").first()
        segment_count = (
            session.query(models.TranscriptSegment)
            .join(models.ConversationSession, models.TranscriptSegment.session_id == models.ConversationSession.id)
            .filter(models.ConversationSession.user_id == user.id)
            .count()
        )
        assert segment_count == 0

