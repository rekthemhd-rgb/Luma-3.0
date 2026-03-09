import os

TEST_DB_PATH = os.path.abspath("./test_admin_sql.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_admin_sql.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app


def _auth_headers(client: TestClient, email: str, role: str) -> dict[str, str]:
    client.post("/auth/register", json={"email": email, "password": "owner-pass", "role": role})
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    token = response.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_sql_explorer_disabled_by_default() -> None:
    client = TestClient(app)
    os.environ["JARVIS_SQL_EXPLORER_ENABLED"] = "false"
    headers = _auth_headers(client, "sql-disabled@example.com", "OWNER")
    response = client.post("/admin/sql", json={"query": "select 1"}, headers=headers)
    assert response.status_code == 404


def test_sql_explorer_owner_select_only() -> None:
    client = TestClient(app)
    os.environ["JARVIS_SQL_EXPLORER_ENABLED"] = "true"
    headers = _auth_headers(client, "sql-owner@example.com", "OWNER")

    response = client.post("/admin/sql", json={"query": "select 1 as value"}, headers=headers)
    assert response.status_code == 200
    payload = response.json()
    assert payload["columns"] == ["value"]
    assert payload["rows"][0]["value"] == 1

    blocked = client.post("/admin/sql", json={"query": "update users set role='OWNER'"}, headers=headers)
    assert blocked.status_code == 400


def test_sql_explorer_requires_owner() -> None:
    client = TestClient(app)
    os.environ["JARVIS_SQL_EXPLORER_ENABLED"] = "true"
    headers = _auth_headers(client, "sql-guest@example.com", "GUEST")
    response = client.post("/admin/sql", json={"query": "select 1"}, headers=headers)
    assert response.status_code == 403

