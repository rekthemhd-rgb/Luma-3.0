import os
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

TEST_DB_PATH = os.path.abspath("./test_data_access.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_data_access.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": "OWNER"})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_data_query_and_export_flow() -> None:
    client = TestClient(app)
    headers = _auth_headers(client, "data-owner@example.com")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "data-owner@example.com").first()
        memory = models.MemoryItem(user_id=user.id, content="Jarvis onboarding checklist", created_at=datetime.utcnow())
        session.add(memory)
        session.flush()
        memory_id = memory.id

        conversation = models.ConversationSession(user_id=user.id, channel="voice")
        session.add(conversation)
        session.flush()
        summary = models.ConversationSummary(
            session_id=conversation.id,
            summary_md="Discussed onboarding steps",
            decisions_json=[],
            actions_json=[],
            follow_ups_json=[],
            entities_json=[],
            quotes_json=[],
        )
        session.add(summary)

        project = models.ProjectContext(
            user_id=user.id,
            project_key="onboarding",
            name="Onboarding",
            summary="Onboarding project summary",
            stakeholders_json=[],
            commitments_json=[],
            open_questions_json=[],
            next_actions_json=[],
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(project)

        improvement = models.ImprovementRequest(
            user_id=user.id,
            text="Improve onboarding",
            status=models.ImprovementRequestStatus.CAPTURED,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(improvement)
        session.flush()
        ticket = models.DevTicket(
            improvement_id=improvement.id,
            title="Onboarding ticket",
            acceptance_criteria_md="Checklist complete",
            dod_checklist_md="- done",
            status=models.DevTicketStatus.OPEN,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(ticket)
        session.flush()

        with TemporaryDirectory() as tmpdir:
            stored_path = Path(tmpdir) / "asset.txt"
            stored_path.write_text("Onboarding doc")
            asset = models.FileAsset(
                sha256="asset-sha",
                original_path="vault/onboarding.txt",
                stored_path=str(stored_path),
                mime="text/plain",
                size=stored_path.stat().st_size,
                created_at=datetime.utcnow(),
                modified_at=datetime.utcnow(),
                owner_user_id=user.id,
            )
            session.add(asset)
            session.flush()
            asset_id = asset.id

    response = client.post("/data/query", json={"q": "onboarding"}, headers=headers)
    assert response.status_code == 200
    results = response.json()["results"]
    result_ids = {result["id"] for result in results}
    assert f"memory:{memory_id}" in result_ids

    with TemporaryDirectory() as tmpdir:
        export = client.post(
            "/data/export",
            json={"result_ids": [f"memory:{memory_id}"], "target_path": tmpdir, "mode": "copy"},
            headers=headers,
        )
        assert export.status_code == 200
        exports = export.json()["results"]
        assert exports
        assert Path(exports[0]["target_path"]).exists()

    approval = client.post(
        "/data/export",
        json={"result_ids": [f"vault:{asset_id}"], "target_path": "exports", "mode": "move"},
        headers=headers,
    )
    assert approval.status_code == 409

