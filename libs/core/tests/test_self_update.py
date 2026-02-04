import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

pytest.importorskip("sqlalchemy")

ROOT_DIR = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from libs.core import models, self_update
from libs.core.database import Base


@dataclass
class FakeResult:
    command: str
    stdout: str
    stderr: str
    exit_code: int


class FakeRunner(self_update.CommandRunner):
    def __init__(self, exit_code: int = 0):
        self.exit_code = exit_code
        self.commands: list[list[str]] = []

    def run(self, command: list[str]) -> self_update.CommandResult:
        self.commands.append(command)
        return self_update.CommandResult(
            command=" ".join(command),
            stdout="ok",
            stderr="",
            exit_code=self.exit_code,
        )


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'self_update.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def test_self_update_deploy_success(monkeypatch, tmp_path):
    session = _build_session(tmp_path)
    monkeypatch.setattr(self_update.backup_orchestrator, "run_backup", lambda *_args, **_kwargs: None)
    runner = FakeRunner(exit_code=0)
    manager = self_update.SelfUpdateManager(runner=runner)
    try:
        release, attempt = manager.deploy(session, user_id=1, version="v1.0.0", use_built_images_only=True)
        assert release.status == models.ReleaseStatus.SUCCESS
        assert attempt.status == models.DeploymentStatus.SUCCESS
    finally:
        session.close()


def test_self_update_deploy_failure_triggers_rollback(monkeypatch, tmp_path):
    session = _build_session(tmp_path)
    monkeypatch.setattr(self_update.backup_orchestrator, "run_backup", lambda *_args, **_kwargs: None)
    runner = FakeRunner(exit_code=1)
    manager = self_update.SelfUpdateManager(runner=runner)
    try:
        release, attempt = manager.deploy(session, user_id=1, version="v1.0.1", use_built_images_only=True)
        assert release.status in {models.ReleaseStatus.FAILED, models.ReleaseStatus.ROLLED_BACK}
        assert attempt.rollback_performed is True
    finally:
        session.close()
