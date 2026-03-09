from pathlib import Path
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

TEST_DB_PATH = os.path.abspath("./test_intent_action_engine_tasks.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_intent_action_engine_tasks.db")

from libs.core import intent_action_engine, models
from libs.core.database import Base


def _build_session(tmp_path: Path):
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'intent_action_tasks.db'}")
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, expire_on_commit=False)()


def _create_user(session) -> models.User:
    user = models.User(email="intent-action-tasks@example.com", hashed_password="x", role=models.UserRole.OWNER)
    session.add(user)
    session.flush()
    return user


def test_execute_action_spec_tasks_create_and_list(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        created = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "tasks", "action": "create", "args": {"name": "Budget deck vorbereiten"}},
        )
        assert created["status"] == "ok"
        task_id = created["result"]["task_id"]
        assert isinstance(task_id, int)

        listed = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "tasks", "action": "list", "args": {"limit": 3}},
        )
        assert listed["status"] == "ok"
        assert listed["result"]["count"] >= 1
        assert any(item["id"] == task_id for item in listed["result"]["items"])
    finally:
        session.close()


def test_execute_action_spec_tasks_complete_creates_success_run(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        task = models.Task(name="Follow-up", description="Ping client", goal_type="assistant_command", confirmed=True)
        session.add(task)
        session.flush()

        completed = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "tasks", "action": "complete", "args": {"task_id": task.id}},
        )
        assert completed["status"] == "ok"
        run_id = completed["result"]["run_id"]
        run = session.get(models.TaskRun, run_id)
        assert run is not None
        assert run.status == models.TaskStatus.SUCCESS
    finally:
        session.close()


def test_execute_action_spec_tasks_complete_returns_not_found(tmp_path: Path):
    session = _build_session(tmp_path)
    try:
        user = _create_user(session)
        completed = intent_action_engine.execute_action_spec(
            session,
            user,
            {"domain": "tasks", "action": "complete", "args": {"task_id": 999999}},
        )
        assert completed["status"] == "not_found"
    finally:
        session.close()
