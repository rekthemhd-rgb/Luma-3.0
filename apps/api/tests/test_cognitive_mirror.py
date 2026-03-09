import os

TEST_DB_PATH = os.path.abspath("./test_cognitive_mirror.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_cognitive_mirror.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from datetime import datetime, timedelta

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


def test_cognitive_mirror_weekly_report():
    with TestClient(app) as client:
        headers = _auth_headers(client, "mirror@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "mirror@example.com").first()
            assert user
            follow_up = models.FollowUp(
                user_id=user.id,
                due_at=datetime.utcnow() - timedelta(days=1),
                suggested_action="Ich bin frustriert über die Verzögerung.",
                status=models.FollowUpStatus.OPEN,
            )
            session.add(follow_up)
            rejection = models.ApprovalRequest(
                user_id=user.id,
                task_id=None,
                step_index=None,
                action_type="send_email",
                action_payload_json={},
                summary_md="Draft",
                status=models.ApprovalStatus.REJECTED,
            )
            session.add(rejection)

        response = client.get("/mirror/weekly", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert "Weekly Reflection" in payload["summary_md"]
        assert any(metric["label"] == "missed_deadlines" for metric in payload["metrics"])

