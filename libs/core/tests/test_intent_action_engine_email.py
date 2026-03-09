from __future__ import annotations

from pathlib import Path
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

TEST_DB_PATH = os.path.abspath("./test_intent_action_engine_email.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_intent_action_engine_email.db")

from libs.core import intent_action_engine, models
from libs.core.database import Base


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'intent_action_email.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _create_user(session) -> models.User:
    user = models.User(email="intent-action-email@example.com", hashed_password="x", role=models.UserRole.OWNER)
    session.add(user)
    session.flush()
    return user


class _FakeDraft:
    def __init__(self, draft_id: str, to: list[str], subject: str):
        self.id = draft_id
        self.to = to
        self.subject = subject


class _FakeGmailClient:
    def __init__(self):
        self.sent: list[str] = []

    def create_draft(self, to: list[str], subject: str, _body: str):
        return _FakeDraft("draft-xyz", to, subject)

    def send_draft(self, draft_id: str) -> None:
        self.sent.append(draft_id)


def test_execute_action_spec_email_draft_reply_unavailable_without_connector(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "email", "action": "draft_reply", "args": {"to": ["a@example.com"], "body": "Hi"}},
        )
        assert result["status"] == "unavailable"
    finally:
        session.close()


def test_execute_action_spec_email_draft_reply_creates_draft_record(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        client = _FakeGmailClient()
        monkeypatch.setattr("libs.core.intent_action_engine._gmail_client_for_user", lambda *_args, **_kwargs: client)
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {
                "domain": "email",
                "action": "draft_reply",
                "args": {"to": ["a@example.com"], "subject": "Re: Update", "body": "Alles klar."},
            },
        )
        assert result["status"] == "ok"
        record_id = result["result"]["draft_record_id"]
        row = session.get(models.EmailDraft, record_id)
        assert row is not None
        assert row.external_id == "draft-xyz"
        assert row.status == "draft"
    finally:
        session.close()


def test_execute_action_spec_email_send_requires_approved_intent(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        client = _FakeGmailClient()
        monkeypatch.setattr("libs.core.intent_action_engine._gmail_client_for_user", lambda *_args, **_kwargs: client)
        monkeypatch.setattr(
            "libs.core.intent_action_engine.governance.require_approved_action_intent",
            lambda *_args, **_kwargs: (_ for _ in ()).throw(PermissionError("Missing approved action intent")),
        )
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "email", "action": "send", "args": {"draft_id": "draft-xyz"}},
        )
        assert result["status"] == "pending_approval"
        assert not client.sent
    finally:
        session.close()


def test_execute_action_spec_email_send_sends_when_approved(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        task = models.Task(name="email_draft", description="x", goal_type="assistant_command", confirmed=False)
        session.add(task)
        session.flush()
        row = models.EmailDraft(
            user_id=user.id,
            provider="google",
            external_id="draft-xyz",
            to=["a@example.com"],
            subject="Re: Update",
            task_id=task.id,
            status="draft",
            confirmation_hash="hash",
        )
        session.add(row)
        session.flush()

        client = _FakeGmailClient()
        monkeypatch.setattr("libs.core.intent_action_engine._gmail_client_for_user", lambda *_args, **_kwargs: client)
        monkeypatch.setattr(
            "libs.core.intent_action_engine.governance.require_approved_action_intent",
            lambda *_args, **_kwargs: object(),
        )
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "email", "action": "send", "args": {"draft_record_id": row.id}},
        )
        assert result["status"] == "ok"
        assert client.sent == ["draft-xyz"]
        refreshed = session.get(models.EmailDraft, row.id)
        assert refreshed is not None
        assert refreshed.status == "sent"
    finally:
        session.close()
