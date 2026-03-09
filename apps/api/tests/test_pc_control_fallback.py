import json
import os
import time

TEST_DB_PATH = os.path.abspath("./test_pc_control_fallback.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_pc_control_fallback.db")

from app.pc_control_fallback import (
    get_pc_control_fallback_snapshot,
    record_pc_control_execution_result,
    record_pc_control_probe_result,
)
from libs.core import models
from libs.core.database import Base, engine, get_session


def _reset_db(email: str = "pc-fallback@example.com") -> int:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with get_session() as session:
        user = models.User(email=email, hashed_password="placeholder", role=models.UserRole.OWNER)
        session.add(user)
        session.flush()
        user_id = int(user.id)
    return user_id


def test_pc_control_fallback_lock_escalates_with_repeated_failures(monkeypatch) -> None:
    user_id = _reset_db("pc-fallback-escalate@example.com")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_FAILURE_THRESHOLD", "2")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_LOCK_SECONDS", "60")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_LOCK_MULTIPLIER", "2")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_MAX_LOCK_SECONDS", "240")

    with get_session() as session:
        first = record_pc_control_execution_result(session, user_id, success=False)
        second = record_pc_control_execution_result(session, user_id, success=False)
        third = record_pc_control_execution_result(session, user_id, success=False)

    assert first["fallback_active"] is False
    assert first["lock_level"] == 0
    assert first["applied_lock_seconds"] == 0
    assert second["fallback_active"] is True
    assert second["lock_level"] == 1
    assert second["applied_lock_seconds"] == 60
    assert third["fallback_active"] is True
    assert third["lock_level"] == 2
    assert third["applied_lock_seconds"] == 120
    assert int(third["lock_until"]) >= int(second["lock_until"])


def test_pc_control_fallback_lock_level_decays_after_quiet_time(monkeypatch) -> None:
    user_id = _reset_db("pc-fallback-decay@example.com")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_WINDOW_SECONDS", "7200")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_DECAY_SECONDS", "600")

    with get_session() as session:
        now_ts = int(time.time())
        session.add(
            models.Setting(
                key=f"pc_control_exec_health:{user_id}",
                value=json.dumps(
                    {
                        "failures": [now_ts - 1900],
                        "lock_until": now_ts - 10,
                        "lock_level": 3,
                    },
                    separators=(",", ":"),
                ),
            )
        )

    with get_session() as session:
        snapshot = get_pc_control_fallback_snapshot(session, user_id)

    assert snapshot["fallback_active"] is False
    assert snapshot["failure_count"] == 1
    assert snapshot["lock_level"] == 0
    assert snapshot["decay_seconds"] == 600


def test_pc_control_fallback_probe_success_can_unlock_active_fallback(monkeypatch) -> None:
    user_id = _reset_db("pc-fallback-probe@example.com")
    monkeypatch.setenv("PC_CONTROL_FALLBACK_PROBE_RECOVER_SUCCESSES", "2")

    with get_session() as session:
        now_ts = int(time.time())
        session.add(
            models.Setting(
                key=f"pc_control_exec_health:{user_id}",
                value=json.dumps(
                    {
                        "failures": [now_ts - 5],
                        "lock_until": now_ts + 600,
                        "lock_level": 2,
                        "success_streak": 0,
                    },
                    separators=(",", ":"),
                ),
            )
        )

    with get_session() as session:
        first = record_pc_control_probe_result(session, user_id, success=True)
        second = record_pc_control_probe_result(session, user_id, success=True)

    assert first["fallback_active"] is True
    assert first["probe_success_streak"] == 1
    assert first.get("probe_recovered") is False
    assert second["fallback_active"] is False
    assert second["probe_success_streak"] == 2
    assert second.get("probe_recovered") is True
