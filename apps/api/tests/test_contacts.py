import os

TEST_DB_PATH = os.path.abspath("./test_contacts.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_contacts.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "contacts@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "contacts@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _seed_contact() -> tuple[int, int]:
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "contacts@example.com").first()
        contact = models.Contact(
            user_id=user.id,
            name="Max",
            primary_email="max@example.com",
            emails_json=["max@example.com"],
            relationship_type="colleague",
        )
        session.add(contact)
        session.flush()
        relationship = models.Relationship(
            user_id=user.id,
            contact_id=contact.id,
            context="general",
            trust_level=3,
            communication_style=models.CommunicationStyle.NEUTRAL,
            notes="Onboarding",
        )
        session.add(relationship)
        session.flush()
        return contact.id, user.id


def test_contacts_endpoints():
    with TestClient(app) as client:
        headers = _auth_headers(client)
        contact_id, _ = _seed_contact()

        response = client.get("/contacts", headers=headers)
        assert response.status_code == 200
        assert any(contact["id"] == contact_id for contact in response.json())

        update = client.patch(
            f"/contacts/{contact_id}",
            headers=headers,
            json={"company": "Jarvis GmbH", "relationship_type": "client"},
        )
        assert update.status_code == 200
        body = update.json()
        assert body["company"] == "Jarvis GmbH"
        assert body["relationship_type"] == "client"

        relationships = client.get(f"/relationships/{contact_id}", headers=headers)
        assert relationships.status_code == 200
        assert relationships.json()[0]["notes"] == "Onboarding"

