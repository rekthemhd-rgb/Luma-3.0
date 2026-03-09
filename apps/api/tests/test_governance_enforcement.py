import base64
import os
from datetime import datetime
import hashlib

key_bytes = b"0123456789abcdef0123456789abcdef"
os.environ.setdefault("JARVIS_MASTER_KEY", base64.b64encode(key_bytes).decode("utf-8"))
TEST_DB_PATH = os.path.abspath("./test_governance_enforcement.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_governance_enforcement.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import crypto, models
from libs.core.database import get_session


def _create_owner(client: TestClient, email: str) -> str:
    payload = {"email": email, "password": "owner-pass", "role": "OWNER"}
    client.post("/auth/register", json=payload)
    response = client.post("/auth/login", data={"username": email, "password": "owner-pass"})
    return response.json()["access_token"]


def _create_oauth_account(session, user_id: int) -> None:
    access = crypto.encrypt("token")
    account = models.OAuthAccount(
        provider="google",
        user_id=user_id,
        access_token_enc=access.ciphertext,
        refresh_token_enc=None,
        scopes=["mail.read"],
        created_at=datetime.utcnow(),
    )
    session.add(account)


def test_email_send_requires_approved_action_intent():
    client = TestClient(app)
    access_token = _create_owner(client, "owner_email@example.com")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "owner_email@example.com").first()
        _create_oauth_account(session, user.id)
        task = models.Task(name="email", created_at=datetime.utcnow())
        session.add(task)
        session.flush()
        confirmation_token = "confirm-token"
        confirmation_hash = hashlib.sha256(confirmation_token.encode("utf-8")).hexdigest()
        draft = models.EmailDraft(
            user_id=user.id,
            provider="google",
            external_id="draft-1",
            to=["test@example.com"],
            subject="Hello",
            task_id=task.id,
            confirmation_hash=confirmation_hash,
            created_at=datetime.utcnow(),
        )
        session.add(draft)
        session.flush()
        draft_id = draft.id

    response = client.post(
        f"/email/drafts/{draft_id}/send",
        json={"confirmation_token": confirmation_token},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Missing approved action intent"


def test_smarthome_action_requires_approval():
    client = TestClient(app)
    access_token = _create_owner(client, "owner_smarthome@example.com")
    response = client.post(
        "/smarthome/action",
        json={"domain": "lock", "service": "unlock", "entity_id": "lock.front_door"},
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "pending_approval"


def test_trade_approval_requires_action_intent():
    client = TestClient(app)
    access_token = _create_owner(client, "owner_trade@example.com")
    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "owner_trade@example.com").first()
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_type="execute_trade",
            action_payload_json={},
            summary_md="Trade approval",
            status=models.ApprovalStatus.PENDING,
            created_at=datetime.utcnow(),
        )
        session.add(approval)
        session.flush()
        approval_id = approval.id

    response = client.post(
        f"/approvals/{approval_id}/approve",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert response.status_code == 403
    assert response.json()["detail"] == "Approval request missing action intent"

