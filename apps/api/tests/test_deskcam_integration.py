import base64
import os
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_deskcam.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_deskcam.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("JARVIS_MASTER_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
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


def test_deskcam_device_session_and_snapshot_flow() -> None:
    with TestClient(app) as client:
        headers = _auth_headers(client, "deskcam@example.com")
        device_register = client.post(
            "/devices/register",
            headers=headers,
            json={"device_type": "pi_cam", "name": "DeskCam"},
        )
        assert device_register.status_code == 201
        device_token = device_register.json()["token"]
        device_headers = {"X-Device-Token": device_token}

        start_session = client.post("/vision/device/session/start", headers=device_headers)
        assert start_session.status_code == 200
        session_id = start_session.json()["session_id"]

        with get_session() as session:
            setting = session.query(models.Setting).filter(models.Setting.key == "deskcam_active_session_id").first()
            assert setting is not None
            assert setting.value == str(session_id)

        snapshot_request = client.post(
            "/assistant/command",
            headers=headers,
            json={
                "text": "Jarvis, speichere einen Schnappschuss",
                "channel": "voice",
                "push_to_talk": True,
            },
        )
        assert snapshot_request.status_code == 200

        pending = client.get("/approvals/pending", headers=headers)
        assert pending.status_code == 200
        approvals = pending.json()
        approval = next(item for item in approvals if item["action_type"] == "vision_snapshot")
        approval_id = approval["id"]
        assert approval["action_payload_json"]["session_id"] == session_id

        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert approve.status_code == 200
        assert approve.json()["status"] == models.ApprovalStatus.APPROVED.value

        image_base64 = base64.b64encode(b"deskcam-frame").decode("ascii")
        store_snapshot = client.post(
            f"/vision/session/{session_id}/snapshot",
            headers=device_headers,
            json={"approval_id": approval_id, "image_base64": image_base64, "ts": datetime.utcnow().isoformat()},
        )
        assert store_snapshot.status_code == 200

        with get_session() as session:
            snapshot = session.query(models.VisionSnapshot).filter(models.VisionSnapshot.session_id == session_id).first()
            assert snapshot is not None
            approval_record = session.get(models.ApprovalRequest, approval_id)
            assert approval_record is not None
            assert approval_record.action_payload_json.get("snapshot_id") == snapshot.id

