import os

TEST_DB_PATH = os.path.abspath("./test_email_intelligence.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_email_intelligence.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.email import get_gmail_client


class FakeGmailClient:
    def __init__(self):
        self.sent = []
        self.drafts = {}

    def search(self, query: str):
        return [
            type(
                "Msg",
                (),
                {
                    "id": "m1",
                    "thread_id": "t1",
                    "subject": "Subject",
                    "snippet": "Can you review this?",
                    "from_email": "boss@example.com",
                    "to": ["me@example.com"],
                    "received_at": "now",
                },
            )
        ]

    def read(self, message_id: str):
        return self.search("")[0]

    def thread(self, thread_id: str):
        return [
            type(
                "Msg",
                (),
                {
                    "id": "m1",
                    "thread_id": thread_id,
                    "subject": "Subject",
                    "snippet": "Can you review this?",
                    "from_email": "boss@example.com",
                    "to": ["me@example.com"],
                    "received_at": "now",
                },
            ),
            type(
                "Msg",
                (),
                {
                    "id": "m2",
                    "thread_id": thread_id,
                    "subject": "Subject",
                    "snippet": "Thanks!",
                    "from_email": "me@example.com",
                    "to": ["boss@example.com"],
                    "received_at": "later",
                },
            ),
        ]

    def create_draft(self, to, subject, body):
        draft_id = f"draft-{len(self.drafts)+1}"
        self.drafts[draft_id] = {"to": to, "subject": subject, "body": body}
        return type("Draft", (), {"id": draft_id, "to": to, "subject": subject})

    def send_draft(self, draft_id: str):
        self.sent.append(draft_id)


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "emailint@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "emailint@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_inbox_and_thread_endpoints():
    fake = FakeGmailClient()
    app.dependency_overrides[get_gmail_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        inbox = client.get("/email/inbox", headers=headers)
        assert inbox.status_code == 200
        assert inbox.json()[0]["suggested_action"] == "reply"

        thread = client.get("/email/thread/t1", headers=headers)
        assert thread.status_code == 200
        assert thread.json()["thread_id"] == "t1"
        assert thread.json()["messages"]
    app.dependency_overrides.clear()


def test_draft_reply_options():
    fake = FakeGmailClient()
    app.dependency_overrides[get_gmail_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        reply = client.post(
            "/email/draft_reply",
            headers=headers,
            json={"thread_id": "t1", "stance": "I can review by Friday"},
        )
        assert reply.status_code == 200
        payload = reply.json()
        assert len(payload["options"]) == 3
        assert payload["options"][0]["draft_id"]
    app.dependency_overrides.clear()


def test_send_draft_creates_approval():
    fake = FakeGmailClient()
    app.dependency_overrides[get_gmail_client] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/email/send_draft",
            headers=headers,
            json={"draft_id": "draft-1"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["action_type"] == "send_email"
        assert payload["status"] == "pending"
    app.dependency_overrides.clear()

