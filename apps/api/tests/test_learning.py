import os
from datetime import datetime

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session
from libs.core.learning import record_preference_adjustment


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


def test_learning_adjustment_threshold_and_api():
    with TestClient(app) as client:
        headers = _auth_headers(client, "learning@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "learning@example.com").first()
            for _ in range(3):
                record_preference_adjustment(
                    session,
                    user.id,
                    what_changed="email_draft",
                    before="draft",
                    after="approved",
                )
            session.commit()

        res = client.get("/learning/adjustments", headers=headers)
        assert res.status_code == 200
        adjustments = res.json()
        assert adjustments[0]["frequency"] >= 3

        update = client.patch(
            f"/learning/adjustments/{adjustments[0]['id']}",
            headers=headers,
            json={"status": "applied"},
        )
        assert update.status_code == 200
        assert update.json()["status"] == "applied"


def test_draft_diff_updates_behavior_model():
    with TestClient(app) as client:
        headers = _auth_headers(client, "behavior@example.com")
        diff = client.post(
            "/learning/draft-diffs",
            headers=headers,
            json={
                "source": "email",
                "before_text": "Hi Alex, just checking in. Thanks!",
                "after_text": "Hello Alex, following up on the update. Best regards,",
            },
        )
        assert diff.status_code == 201
        tags = diff.json()["change_tags"]
        assert "more_formal" in tags

        behavior = client.get("/learning/behavior", headers=headers)
        assert behavior.status_code == 200
        style = behavior.json()["writing_style_json"]
        assert style["edit_count"] >= 1


def test_behavior_model_reset_is_reversible():
    with TestClient(app) as client:
        headers = _auth_headers(client, "reset@example.com")
        diff = client.post(
            "/learning/draft-diffs",
            headers=headers,
            json={
                "source": "email",
                "before_text": "Hi team, quick note.",
                "after_text": "Hello team, following up with more detail.",
            },
        )
        assert diff.status_code == 201

        behavior = client.get("/learning/behavior", headers=headers)
        assert behavior.status_code == 200
        assert behavior.json()["writing_style_json"]

        reset = client.post("/learning/behavior/reset", headers=headers)
        assert reset.status_code == 200
        payload = reset.json()
        assert payload["writing_style_json"] == {}
        assert payload["common_corrections_json"] == {}
