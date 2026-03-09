import os

TEST_DB_PATH = os.path.abspath("./test_memory.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_memory.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "memory@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "memory@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_memory_create_search_forget():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        create = client.post(
            "/memory",
            headers=headers,
            json={
                "type": "semantic",
                "content": "Remember the onboarding checklist",
                "source": "runbook",
                "tags": ["onboarding"],
            },
        )
        assert create.status_code == 201

        search = client.get("/memory/search", params={"q": "onboarding"})
        assert search.status_code == 200
        assert search.json()["items"]

        forget = client.post("/memory/forget", headers=headers, json={"tag": "onboarding"})
        assert forget.status_code == 200
        assert forget.json()["deleted"] >= 1


def test_memory_rejects_secrets():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        create = client.post(
            "/memory",
            headers=headers,
            json={
                "type": "semantic",
                "content": "api_key=12345",
            },
        )
        assert create.status_code == 400

