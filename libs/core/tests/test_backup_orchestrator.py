import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

ROOT_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from libs.core import backup_orchestrator, models
from libs.core.database import Base


def _build_session(db_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{db_path}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def test_backup_run_and_rotation(monkeypatch, tmp_path):
    db_path = tmp_path / "test_backup.db"
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("BACKUP_RETENTION_LIMIT", "1")
    object_store = tmp_path / "object_store"
    object_store.mkdir()
    (object_store / "note.txt").write_text("hello", encoding="utf-8")
    monkeypatch.setenv("VAULT_OBJECT_STORE_PATH", str(object_store))

    def fake_pg_dump(path: Path) -> None:
        path.write_bytes(b"dummy")

    monkeypatch.setattr(backup_orchestrator, "_run_pg_dump", fake_pg_dump)

    session = _build_session(db_path)
    try:
        session.add(models.Setting(key="example", value="value"))
        session.flush()
        snapshot_one = backup_orchestrator.run_backup(session, user_id=1)
        snapshot_two = backup_orchestrator.run_backup(session, user_id=1)
        remaining = backup_orchestrator.list_backups(session, user_id=1)
    finally:
        session.close()

    assert snapshot_one.backup_id != snapshot_two.backup_id
    assert len(remaining) == 1


def test_restore_backup_updates_settings(monkeypatch, tmp_path):
    db_path = tmp_path / "restore_backup.db"
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setenv("VAULT_OBJECT_STORE_PATH", str(tmp_path / "object_store"))

    def fake_pg_dump(path: Path) -> None:
        path.write_bytes(b"dummy")

    def fake_restore_pg_dump(path: Path) -> None:
        return None

    monkeypatch.setattr(backup_orchestrator, "_run_pg_dump", fake_pg_dump)
    monkeypatch.setattr(backup_orchestrator, "_restore_pg_dump", fake_restore_pg_dump)

    session = _build_session(db_path)
    try:
        session.add(models.Setting(key="restore_me", value="old"))
        session.flush()
        snapshot = backup_orchestrator.run_backup(session, user_id=1)
        session.query(models.Setting).filter(models.Setting.key == "restore_me").delete()
        session.flush()
        backup_orchestrator.restore_backup(session, user_id=1, backup_id=snapshot.backup_id)
        restored = session.query(models.Setting).filter(models.Setting.key == "restore_me").first()
        assert restored is not None
    finally:
        session.close()
