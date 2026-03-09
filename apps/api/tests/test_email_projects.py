import os

TEST_DB_PATH = os.path.abspath("./test_email_projects.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_email_projects.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.email import get_gmail_client


class FakeGmailClient:
    def search(self, query: str):
        return [
            type(
                "Msg",
                (),
                {
                    "id": "m1",
                    "thread_id": "t1",
                    "subject": "Angebot",
                    "snippet": "Offene Punkte?",
                    "from_email": "mueller@example.com",
                    "to": ["me@example.com"],
                    "received_at": "2025-02-10T10:00:00Z",
                },
            ),
            type(
                "Msg",
                (),
                {
                    "id": "m2",
                    "thread_id": "t2",
                    "subject": "Angebot",
                    "snippet": "Bitte Rückmeldung.",
                    "from_email": "mueller@example.com",
                    "to": ["me@example.com"],
                    "received_at": "2025-02-12T10:00:00Z",
                },
            ),
        ]

    def read(self, message_id: str):
        return self.search("")[0]

    def thread(self, thread_id: str):
        messages = self.search("")
        return [msg for msg in messages if msg.thread_id == thread_id]

    def create_draft(self, to, subject, body):
        return type("Draft", (), {"id": "draft-1", "to": to, "subject": subject})

    def send_draft(self, draft_id: str):
        return None


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "projects@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "projects@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_projects_cluster_by_thread():
    fake = FakeGmailClient()
    app.dependency_overrides[get_gmail_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        thread_one = client.get("/email/thread/t1", headers=headers)
        assert thread_one.status_code == 200
        thread_two = client.get("/email/thread/t2", headers=headers)
        assert thread_two.status_code == 200

        projects = client.get("/email/projects", headers=headers)
        assert projects.status_code == 200
        data = projects.json()
        assert len(data) == 1
        project = data[0]
        assert "Angebot" in project["name"]
        assert set(project["thread_ids"]) == {"t1", "t2"}
    app.dependency_overrides.clear()

