import os
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_device_comms.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_device_comms.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("JARVIS_MASTER_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _create_owner(client: TestClient, email: str) -> str:
    payload = {"email": email, "password": "owner-pass", "role": "OWNER"}
    client.post("/auth/register", json=payload)
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    return response.json()["access_token"]


def _register_device(client: TestClient, access_token: str, device_type: str = "phone") -> str:
    response = client.post(
        "/devices/register",
        json={"device_type": device_type, "name": "Jarvis Device"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 201
    return response.json()["token"]


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_device_can_issue_commands_and_approvals():
    _reset_db()
    client = TestClient(app)
    access_token = _create_owner(client, "owner_device@example.com")
    device_token = _register_device(client, access_token)

    response = client.post(
        "/assistant/command",
        json={"text": "hello", "push_to_talk": True},
        headers={"X-Device-Token": device_token},
    )
    assert response.status_code == 200
    assert "text" in response.json()

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "owner_device@example.com").first()
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_type="noop",
            action_payload_json={},
            summary_md="Test approval",
            status=models.ApprovalStatus.PENDING,
            created_at=datetime.utcnow(),
        )
        session.add(approval)
        session.flush()
        approval_id = approval.id

    response = client.post(
        f"/approvals/{approval_id}/approve",
        headers={"X-Device-Token": device_token},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "approved"


def test_events_require_device_token():
    _reset_db()
    client = TestClient(app)
    response = client.get("/events")
    assert response.status_code == 422

