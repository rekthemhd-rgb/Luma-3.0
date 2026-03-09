import base64
import os

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_improvements.db"
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "improve@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "improve@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_improvement_flow() -> None:
    _reset_db()
    db_path = "test_improvements.db"
    try:
        with TestClient(app) as client:
            headers = _auth_headers(client)

            improvement = client.post(
                "/improvements",
                headers=headers,
                json={"text": "Improve Jarvis to summarize improvements."},
            )
            assert improvement.status_code == 201
            improvement_id = improvement.json()["id"]

            ticket = client.post(
                f"/improvements/{improvement_id}/clarify",
                headers=headers,
                json={"title": "Summarize improvements", "acceptance_criteria_md": ""},
            )
            assert ticket.status_code == 201
            ticket_id = ticket.json()["id"]

            plan = client.post(
                f"/improvements/tickets/{ticket_id}/plan",
                headers=headers,
            )
            assert plan.status_code == 200
            assert plan.json()["plan_json"]["steps"]

            patch = client.post(
                f"/improvements/tickets/{ticket_id}/patches",
                headers=headers,
                json={"diff": "--- a/file\n+++ b/file\n+change", "test_results_json": {"pytest": "ok"}},
            )
            assert patch.status_code == 201
            patch_id = patch.json()["id"]

            patch_detail = client.get(f"/improvements/patches/{patch_id}", headers=headers)
            assert patch_detail.status_code == 200
            assert "change" in patch_detail.json()["diff"]
    finally:
        engine.dispose()
        if os.path.exists(db_path):
            os.remove(db_path)

