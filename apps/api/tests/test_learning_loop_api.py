import os

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_learning_loop_api.db"
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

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


def test_learning_items_and_adjustment_apply_rollback_endpoints():
    with TestClient(app) as client:
        headers = _auth_headers(client, "learning-loop-api@example.com")
        trigger = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "nein, falsch, so nicht"},
        )
        assert trigger.status_code == 200

        items = client.get("/learning/items", headers=headers)
        assert items.status_code == 200
        # At least seeded by correction or manually inserted below.

        adjustments = client.get("/learning/adjustments", headers=headers)
        assert adjustments.status_code == 200

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "learning-loop-api@example.com").first()
            item = models.LearningItem(
                user_id=user.id,
                type=models.LearningItemType.FACT_ERROR,
                context_json={"reason": "test"},
                evidence_json={"reason": "test"},
            )
            session.add(item)
            session.flush()
            adj = models.LearningAdjustment(
                user_id=user.id,
                learning_item_id=item.id,
                proposal_json={
                    "kind": "knowledge_correction",
                    "tier": 1,
                    "fact": "Der Nutzer bevorzugt kurze Antworten.",
                    "citation_note": "api_test",
                },
                status=models.LearningAdjustmentStatus.PROPOSED,
            )
            session.add(adj)
            session.commit()
            adj_id = adj.id

        applied = client.post(f"/learning/adjustments/{adj_id}/apply", headers=headers)
        assert applied.status_code == 200
        assert applied.json()["status"] == "applied"

        rolled_back = client.post(f"/learning/adjustments/{adj_id}/rollback", headers=headers)
        assert rolled_back.status_code == 200
        assert rolled_back.json()["status"] == "rolled_back"
