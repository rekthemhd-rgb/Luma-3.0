import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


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


def test_idea_lifecycle():
    with TestClient(app) as client:
        headers = _auth_headers(client, "ideas@example.com")
        create = client.post(
            "/ideas",
            headers=headers,
            json={"title": "New feature", "description": "Build ideation flow"},
        )
        assert create.status_code == 201
        idea_id = create.json()["id"]
        evaluate = client.post(
            f"/ideas/{idea_id}/evaluate",
            headers=headers,
            json={
                "value": "High",
                "feasibility": "Medium",
                "risk": "Low",
                "next_steps": ["Draft scope"],
            },
        )
        assert evaluate.status_code == 200
        decide = client.post(
            f"/ideas/{idea_id}/decision",
            headers=headers,
            json={"decision": "go", "rationale": "Aligned with goals"},
        )
        assert decide.status_code == 200
        convert = client.post(f"/ideas/{idea_id}/convert", headers=headers)
        assert convert.status_code == 200
