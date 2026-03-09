import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_assistant_voice_ux.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_assistant_voice_ux.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _create_approval(session, user_id: int, summary: str, created_at: datetime) -> models.ApprovalRequest:
    approval = models.ApprovalRequest(
        user_id=user_id,
        action_type="send_email",
        action_payload_json={"to": "voice@example.com", "body": "secret"},
        summary_md=summary,
        status=models.ApprovalStatus.PENDING,
        created_at=created_at,
    )
    session.add(approval)
    session.flush()
    return approval


def test_voice_approval_details_and_numbered_approval():
    with TestClient(app) as client:
        email = "voice-approval@example.com"
        headers = _auth_headers(client, email)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            first = _create_approval(session, user.id, "First approval", datetime.utcnow())
            second = _create_approval(
                session,
                user.id,
                "Second approval",
                datetime.utcnow() + timedelta(seconds=1),
            )
            first_id = first.id
            second_id = second.id

        details = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, zeig Details", "channel": "voice", "push_to_talk": True},
        )
        assert details.status_code == 200
        assert "First approval" in details.json()["text"]

        approve = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, genehmige Nummer 2", "channel": "voice", "push_to_talk": True},
        )
        assert approve.status_code == 200
        assert str(second_id) in approve.json()["text"]

        with get_session() as session:
            first_updated = session.get(models.ApprovalRequest, first_id)
            second_updated = session.get(models.ApprovalRequest, second_id)
            assert first_updated.status == models.ApprovalStatus.PENDING
            assert second_updated.status == models.ApprovalStatus.APPROVED


def test_voice_mode_creates_approval():
    with TestClient(app) as client:
        email = "voice-mode@example.com"
        headers = _auth_headers(client, email)
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, Fokusmodus", "channel": "voice", "push_to_talk": True},
        )
        assert response.status_code == 200

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            approval = (
                session.query(models.ApprovalRequest)
                .filter(
                    models.ApprovalRequest.user_id == user.id,
                    models.ApprovalRequest.action_type == "activate_scene",
                )
                .first()
            )
            assert approval is not None
            assert approval.status == models.ApprovalStatus.PENDING


def test_voice_short_response_toggle_updates_setting():
    with TestClient(app) as client:
        email = "voice-short@example.com"
        headers = _auth_headers(client, email)
        enable = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, antworte kurz", "channel": "voice", "push_to_talk": True},
        )
        assert enable.status_code == 200

        with get_session() as session:
            setting = session.query(models.Setting).filter(models.Setting.key == "short_responses").first()
            assert setting is not None
            assert setting.value == "true"

        disable = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, normale Antworten", "channel": "voice", "push_to_talk": True},
        )
        assert disable.status_code == 200

        with get_session() as session:
            setting = session.query(models.Setting).filter(models.Setting.key == "short_responses").first()
            assert setting is not None
            assert setting.value == "false"

