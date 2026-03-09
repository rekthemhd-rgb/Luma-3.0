import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_followups.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_followups.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "followup@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "followup@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_followup() -> int:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "followup@example.com").first()
        followup = models.FollowUp(
            user_id=user.id,
            source="email",
            due_at=datetime.utcnow() + timedelta(days=3),
            suggested_action="Follow up on proposal",
            status=models.FollowUpStatus.OPEN,
            priority=60,
        )
        session.add(followup)
        session.flush()
        return followup.id


def test_followups_endpoints():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        followup_id = _seed_followup()

        response = client.get("/follow-ups", headers=headers)
        assert response.status_code == 200
        assert any(item["id"] == followup_id for item in response.json())

        update = client.patch(
            f"/follow-ups/{followup_id}",
            headers=headers,
            json={"status": "completed"},
        )
        assert update.status_code == 200
        assert update.json()["status"] == "completed"

