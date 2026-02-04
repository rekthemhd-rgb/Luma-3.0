from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from apps.api.app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_privacy_policy_defaults_and_update():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_privacy1@example.com")
    policy = client.get("/privacy/policy", headers=headers)
    assert policy.status_code == 200
    assert policy.json()["store_audio_default"] is False
    assert policy.json()["store_transcript_default"] is True
    assert policy.json()["retention_days_vision_observations"] == 7
    assert policy.json()["retention_days_vision_snapshots"] == 30

    updated = client.patch(
        "/privacy/policy",
        headers=headers,
        json={
            "retention_days_transcripts": 14,
            "auto_purge_enabled": False,
        },
    )
    assert updated.status_code == 200
    assert updated.json()["retention_days_transcripts"] == 14
    assert updated.json()["auto_purge_enabled"] is False


def test_privacy_purge_now_removes_expired_conversation_data():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_privacy2@example.com")
    client.patch(
        "/privacy/policy",
        headers=headers,
        json={"retention_days_transcripts": 1, "retention_days_summaries": 1},
    )
    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_privacy2@example.com").first()
        convo = models.ConversationSession(
            user_id=user.id,
            channel="voice",
            status=models.ConversationStatus.SAVE,
            started_at=datetime.utcnow() - timedelta(days=2),
            ended_at=datetime.utcnow() - timedelta(days=2),
            audio_enabled=False,
        )
        session.add(convo)
        session.flush()
        session.add(
            models.TranscriptSegment(
                session_id=convo.id,
                t_start=0.0,
                t_end=1.0,
                text="Old transcript segment",
            )
        )
        session.add(
            models.ConversationSummary(
                session_id=convo.id,
                summary_md="Old summary",
                decisions_json=[],
                actions_json=[],
                follow_ups_json=[],
                entities_json=[],
            )
        )
        session.flush()
        convo_id = convo.id

    purge = client.post("/privacy/purge_now", headers=headers)
    assert purge.status_code == 200
    assert "deleted_vision_observations" in purge.json()
    assert "deleted_vision_snapshots" in purge.json()

    with get_session() as session:
        remaining_segments = (
            session.query(models.TranscriptSegment)
            .filter(models.TranscriptSegment.session_id == convo_id)
            .count()
        )
        remaining_summaries = (
            session.query(models.ConversationSummary)
            .filter(models.ConversationSummary.session_id == convo_id)
            .count()
        )
        assert remaining_segments == 0
        assert remaining_summaries == 0
