import base64
import os
from datetime import datetime, timedelta
from tempfile import TemporaryDirectory

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_vision.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("JARVIS_MASTER_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")

from fastapi.testclient import TestClient

from apps.api.app.main import app
from libs.core import models, privacy
from libs.core.database import Base, engine, get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_vision_session_flow_and_latest_observation():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_vision@example.com")
    device = client.post(
        "/devices/register",
        json={"device_type": "pi_cam", "name": "Desk Camera"},
        headers=headers,
    )
    assert device.status_code == 201
    device_token = device.json()["token"]

    start = client.post("/vision/session/start", headers=headers)
    assert start.status_code == 200
    session_id = start.json()["session_id"]

    observation = client.post(
        f"/vision/session/{session_id}/observation",
        headers={"X-Device-Token": device_token},
        json={
            "ts": datetime.utcnow().isoformat(),
            "ocr_text": "Line 1",
            "objects_json": [{"label": "bottle", "confidence": 0.7}],
            "scene_summary": "A bottle on a table.",
        },
    )
    assert observation.status_code == 200

    latest = client.get(f"/vision/session/{session_id}/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["ocr_text"] == "Line 1"

    face_tracks = client.post(
        f"/vision/session/{session_id}/faces",
        headers={"X-Device-Token": device_token},
        json=[
            {
                "track_id": "face-1",
                "last_seen_ts": datetime.utcnow().isoformat(),
                "bbox_json": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4},
                "embedding_vector": [0.1, 0.2, 0.3],
            }
        ],
    )
    assert face_tracks.status_code == 200

    assign = client.post(
        "/people/assign_current_face",
        headers=headers,
        json={"session_id": session_id, "display_name": "Max"},
    )
    assert assign.status_code == 200
    label_id = assign.json()["id"]

    persist = client.post("/people/persist_label", headers=headers, json={"person_label_id": label_id})
    assert persist.status_code == 200
    approval_id = persist.json()["id"]

    approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
    assert approve.status_code == 200
    with get_session() as session:
        embeddings = (
            session.query(models.FaceEmbedding)
            .filter(models.FaceEmbedding.person_label_id == label_id)
            .all()
        )
        assert embeddings

    snapshot = client.post(f"/vision/session/{session_id}/snapshot/request", headers=headers)
    assert snapshot.status_code == 200
    assert snapshot.json()["action_type"] == "vision_snapshot"
    approval_id = snapshot.json()["id"]

    approve_snapshot = client.post(f"/approvals/{approval_id}/approve", headers=headers)
    assert approve_snapshot.status_code == 200

    snapshot_bytes = base64.b64encode(b"snapshot-bytes").decode("utf-8")
    previous_store = os.environ.get("VAULT_OBJECT_STORE_PATH")
    with TemporaryDirectory() as tmpdir:
        os.environ["VAULT_OBJECT_STORE_PATH"] = tmpdir
        stored = client.post(
            f"/vision/session/{session_id}/snapshot",
            headers={"X-Device-Token": device_token},
            json={"approval_id": approval_id, "image_base64": snapshot_bytes},
        )
        assert stored.status_code == 200
        assert stored.json()["session_id"] == session_id
        assert os.path.exists(stored.json()["image_path"])
    if previous_store is None:
        os.environ.pop("VAULT_OBJECT_STORE_PATH", None)
    else:
        os.environ["VAULT_OBJECT_STORE_PATH"] = previous_store

    stop = client.post("/vision/session/stop", headers=headers, json={"session_id": session_id})
    assert stop.status_code == 200


def test_vision_discard_command_purges_observations():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_vision_discard@example.com")
    start = client.post("/vision/session/start", headers=headers)
    session_id = start.json()["session_id"]
    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_vision_discard@example.com").first()
        session.add(
            models.VisionObservation(
                session_id=session_id,
                ts=datetime.utcnow(),
                ocr_text="Secret",
                objects_json=[{"label": "note"}],
                scene_summary="Sensitive scene",
            )
        )
        session.add(
            models.VisionSnapshot(
                session_id=session_id,
                user_id=user.id,
                ts=datetime.utcnow(),
                image_path="/tmp/placeholder.jpg",
            )
        )
    discard = client.post(
        "/assistant/command",
        headers=headers,
        json={"text": "Jarvis, alles verwerfen", "channel": "voice", "push_to_talk": True},
    )
    assert discard.status_code == 200
    with get_session() as session:
        obs_count = (
            session.query(models.VisionObservation)
            .filter(models.VisionObservation.session_id == session_id)
            .count()
        )
        snap_count = (
            session.query(models.VisionSnapshot)
            .filter(models.VisionSnapshot.session_id == session_id)
            .count()
        )
        assert obs_count == 0
        assert snap_count == 0


def test_vision_retention_purge_removes_expired_data():
    _reset_db()
    client = TestClient(app)
    headers = _auth_headers(client, "owner_vision_purge@example.com")
    client.patch(
        "/privacy/policy",
        headers=headers,
        json={"retention_days_vision_observations": 1, "retention_days_vision_snapshots": 1},
    )
    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_vision_purge@example.com").first()
        record = models.VisionSession(user_id=user.id, status="active", started_at=datetime.utcnow())
        session.add(record)
        session.flush()
        session.add(
            models.VisionObservation(
                session_id=record.id,
                ts=datetime.utcnow() - timedelta(days=2),
                ocr_text="Old",
            )
        )
        previous_store = os.environ.get("VAULT_OBJECT_STORE_PATH")
        with TemporaryDirectory() as tmpdir:
            os.environ["VAULT_OBJECT_STORE_PATH"] = tmpdir
            snapshot_path = os.path.join(tmpdir, "snapshot.jpg")
            with open(snapshot_path, "wb") as handle:
                handle.write(b"old-snapshot")
            session.add(
                models.VisionSnapshot(
                    session_id=record.id,
                    user_id=user.id,
                    ts=datetime.utcnow() - timedelta(days=2),
                    image_path=snapshot_path,
                )
            )
            session.flush()
            purge_result = privacy.purge_expired_vision_data(session, user_id=user.id, force=True)
            assert purge_result["deleted_vision_observations"] == 1
            assert purge_result["deleted_vision_snapshots"] == 1
        if previous_store is None:
            os.environ.pop("VAULT_OBJECT_STORE_PATH", None)
        else:
            os.environ["VAULT_OBJECT_STORE_PATH"] = previous_store

