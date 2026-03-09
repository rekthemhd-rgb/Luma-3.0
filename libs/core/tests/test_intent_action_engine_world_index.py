from __future__ import annotations

from pathlib import Path
import os
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

TEST_DB_PATH = os.path.abspath("./test_intent_action_engine_world_index.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_intent_action_engine_world_index.db")

from libs.core import intent_action_engine, models
from libs.core.database import Base


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'intent_action_world_index.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _create_user(session) -> models.User:
    user = models.User(email="intent-action-world@example.com", hashed_password="x", role=models.UserRole.OWNER)
    session.add(user)
    session.flush()
    return user


def test_world_index_files_executes_indexer(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        monkeypatch.setattr(
            "libs.core.intent_action_engine.world_file_indexer.index_files",
            lambda *_args, **_kwargs: SimpleNamespace(scanned=12, indexed_new=3, reindexed=1, skipped=8, errors=0),
        )
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "world", "action": "index", "args": {"index_type": "files", "roots": ["C:/tmp"]}},
        )
        assert result["status"] == "ok"
        assert result["result"]["index_type"] == "files"
        assert result["result"]["scanned"] == 12
    finally:
        session.close()


def test_world_index_email_executes_indexer(monkeypatch, tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        monkeypatch.setattr(
            "libs.core.intent_action_engine.world_email_history.index_email_history",
            lambda *_args, **_kwargs: SimpleNamespace(fetched=20, inserted=7, skipped=13),
        )
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "world", "action": "index", "args": {"index_type": "email", "max_messages": 50}},
        )
        assert result["status"] == "ok"
        assert result["result"]["index_type"] == "email"
        assert result["result"]["inserted"] == 7
    finally:
        session.close()


def test_world_index_rejects_missing_roots_for_files(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        result = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "world", "action": "index", "args": {"index_type": "files"}},
        )
        assert result["status"] == "invalid"
    finally:
        session.close()
