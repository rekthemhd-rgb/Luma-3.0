import os

TEST_DB_PATH = os.path.abspath("./test_dev_copilot.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_dev_copilot.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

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


def test_create_project_and_plan():
    with TestClient(app) as client:
        headers = _auth_headers(client, "dev@example.com")
        create = client.post(
            "/dev/projects",
            headers=headers,
            json={
                "name": "Jarvis",
                "repo_url_or_path": "/workspace/jarvis",
                "stack": "python",
                "goals": ["Add dev copilot"],
            },
        )
        assert create.status_code == 200
        project_id = create.json()["id"]
        plan = client.post(
            f"/dev/projects/{project_id}/plan",
            headers=headers,
            json={"goals": ["Add endpoints", "Add UI"]},
        )
        assert plan.status_code == 200
        assert plan.json()["tickets_json"]


def test_create_patch_and_list():
    with TestClient(app) as client:
        headers = _auth_headers(client, "dev-patch@example.com")
        project = client.post(
            "/dev/projects",
            headers=headers,
            json={"name": "Jarvis", "repo_url_or_path": "/workspace/jarvis"},
        )
        project_id = project.json()["id"]
        patch = client.post(
            "/dev/patch",
            headers=headers,
            json={
                "project_id": project_id,
                "files": ["README.md"],
                "diff": "--- a/README.md\n+++ b/README.md\n",
            },
        )
        assert patch.status_code == 200
        patches = client.get("/dev/patches", headers=headers)
        assert patches.status_code == 200


def test_run_command_requires_approval_and_allowlist():
    with TestClient(app) as client:
        headers = _auth_headers(client, "dev-run@example.com")
        blocked = client.post("/dev/run", headers=headers, json={"command": "ls"})
        assert blocked.status_code == 400
        allowed = client.post("/dev/run", headers=headers, json={"command": "pytest -q"})
        assert allowed.status_code == 409

