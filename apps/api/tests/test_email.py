import os

TEST_DB_PATH = os.path.abspath("./test_email.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_email.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.email import get_gmail_client


class FakeGmailClient:
    def __init__(self):
        self.sent = []
        self.drafts = {}

    def search(self, query: str):
        return []

    def read(self, message_id: str):
        return {
            "id": message_id,
            "thread_id": f"thread-{message_id}",
            "subject": "Subject",
            "snippet": "Snippet",
            "from_email": "from@example.com",
            "to": ["to@example.com"],
            "received_at": "now",
        }

    def create_draft(self, to, subject, body):
        draft_id = f"draft-{len(self.drafts)+1}"
        self.drafts[draft_id] = {"to": to, "subject": subject, "body": body}
        return type("Draft", (), {"id": draft_id, "to": to, "subject": subject})

    def send_draft(self, draft_id: str):
        self.sent.append(draft_id)


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "email@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "email@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_email_draft_send_requires_confirmation():
    fake = FakeGmailClient()
    app.dependency_overrides[get_gmail_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        draft = client.post(
            "/email/drafts",
            headers=headers,
            json={"to": ["user@example.com"], "subject": "Hello", "body": "Body"},
        )
        assert draft.status_code == 200
        payload = draft.json()

        bad = client.post(
            f"/email/drafts/{payload['id']}/send",
            headers=headers,
            json={"confirmation_token": "bad"},
        )
        assert bad.status_code == 403

        ok = client.post(
            f"/email/drafts/{payload['id']}/send",
            headers=headers,
            json={"confirmation_token": payload["confirmation_token"]},
        )
        assert ok.status_code == 200
        assert fake.sent
    app.dependency_overrides.clear()

