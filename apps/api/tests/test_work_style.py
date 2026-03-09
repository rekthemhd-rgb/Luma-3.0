import os

TEST_DB_PATH = os.path.abspath("./test_work_style.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_work_style.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "workstyle@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "workstyle@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_work_style_endpoints_and_voice_update():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        res = client.get("/work-style", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["meeting_density_preference"] == "balanced"

        patch = client.patch(
            "/work-style",
            headers=headers,
            json={"decision_style": "cautious", "interruption_tolerance": "low"},
        )
        assert patch.status_code == 200
        assert patch.json()["decision_style"] == "cautious"

        voice = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Jarvis, vormittags keine Meetings."},
        )
        assert voice.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "workstyle@example.com").first()
        profile = session.query(models.WorkStyleProfile).filter(models.WorkStyleProfile.user_id == user.id).first()
        assert profile.meeting_density_preference == "no_morning"

