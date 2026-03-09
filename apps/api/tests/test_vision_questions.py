import os
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_vision.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_vision.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from apps.api.app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_vision_question_uses_latest_observation():
    client = TestClient(app)
    headers = _auth_headers(client, "owner_vision_qa@example.com")
    with get_session() as session:
        user = session.query(models.User).filter_by(email="owner_vision_qa@example.com").first()
        vision_session = models.VisionSession(user_id=user.id, status="active", started_at=datetime.utcnow())
        session.add(vision_session)
        session.flush()
        session.add(
            models.VisionObservation(
                session_id=vision_session.id,
                ts=datetime.utcnow(),
                scene_summary="Eine Werkbank mit Schrauben.",
                ocr_text="Schritt 2: Schraube lösen.",
                objects_json=[{"label": "screw"}],
            )
        )
    response = client.post(
        "/assistant/command",
        headers=headers,
        json={"text": "Jarvis, was sehe ich hier?", "channel": "voice", "push_to_talk": True},
    )
    assert response.status_code == 200
    assert "Werkbank" in response.json()["text"]

    read_text = client.post(
        "/assistant/command",
        headers=headers,
        json={"text": "Jarvis, lies mir den Text vor.", "channel": "voice", "push_to_talk": True},
    )
    assert read_text.status_code == 200
    assert "Schritt 2" in read_text.json()["text"]

