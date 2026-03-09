import os
from pathlib import Path

DB_PATH = Path("./test_cognitive_loop.db")
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_cognitive_loop.db")
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_cognitive_loop.db"

from libs.core import cognitive_loop, models
from libs.core.database import Base, SessionLocal, engine


Base.metadata.create_all(bind=engine)


def _make_user(session, email: str = "cog@example.com") -> models.User:
    user = models.User(email=email, hashed_password="x", role=models.UserRole.OWNER, is_active=True)
    session.add(user)
    session.flush()
    return user


def test_plan_generated_with_expected_outcomes_and_bounds():
    action_spec = {
        "id": "a1",
        "domain": "files",
        "action": "search",
        "args": {"query": "budget"},
        "risk_tier": 1,
        "created_at": "2026-03-01T00:00:00Z",
    }
    plan = cognitive_loop.build_plan("find budget file", {}, {}, action_spec, risk_tier=1)
    assert 3 <= len(plan.steps) <= 12
    assert all(step.expected_outcome for step in plan.steps)
    assert any(step.tool == "verify.success" for step in plan.steps)
    assert any(step.tool == "fallback.clarify_or_retry" for step in plan.steps)


def test_executor_records_step_runs():
    with SessionLocal() as session:
        user = _make_user(session, "runs@example.com")
        action_spec = {
            "id": "a2",
            "domain": "system",
            "action": "status",
            "args": {},
            "risk_tier": 1,
            "created_at": "2026-03-01T00:00:00Z",
        }
        task = cognitive_loop.run_for_action(session, user, "check status", action_spec, {}, risk_tier=1)
        session.commit()
        run = session.query(models.TaskRun).filter(models.TaskRun.task_id == task.id).order_by(models.TaskRun.id.desc()).first()
        steps = session.query(models.StepRun).filter(models.StepRun.task_run_id == run.id).all()
        assert run is not None
        assert len(steps) >= 3


def test_failure_triggers_fallback_and_verify_clarification(monkeypatch):
    def _fail_execute(session, user, action_spec):
        return {"status": "not_found", "result": {"detail": "missing"}}

    monkeypatch.setattr("libs.core.intent_action_engine.execute_action_spec", _fail_execute)

    with SessionLocal() as session:
        user = _make_user(session, "fallback@example.com")
        action_spec = {
            "id": "a3",
            "domain": "files",
            "action": "open",
            "args": {"path": "missing.txt"},
            "risk_tier": 1,
            "created_at": "2026-03-01T00:00:00Z",
        }
        task = cognitive_loop.run_for_action(session, user, "open missing file", action_spec, {}, risk_tier=1)
        session.commit()
        payload = task.goal_payload or {}
        execution_run = payload.get("execution_run") or {}
        step_runs = execution_run.get("step_runs") or []
        fallback_steps = [step for step in step_runs if step.get("output", {}).get("recovery") == "clarification"]
        assert fallback_steps


def test_verify_failure_produces_clarification_question(monkeypatch):
    def _disambiguation_execute(session, user, action_spec):
        return {"status": "ok", "result": {"needs_disambiguation": True}}

    monkeypatch.setattr("libs.core.intent_action_engine.execute_action_spec", _disambiguation_execute)

    with SessionLocal() as session:
        user = _make_user(session, "verifyfail@example.com")
        action_spec = {
            "id": "a5",
            "domain": "world",
            "action": "query",
            "args": {"query": "budget"},
            "risk_tier": 1,
            "created_at": "2026-03-01T00:00:00Z",
        }
        task = cognitive_loop.run_for_action(session, user, "query budget", action_spec, {}, risk_tier=1)
        session.commit()
        payload = task.goal_payload or {}
        execution_run = payload.get("execution_run") or {}
        assert execution_run.get("status") == "needs_input"
        assert execution_run.get("clarification_question")


def test_tier2_requires_approval_and_blocks_execution():
    with SessionLocal() as session:
        user = _make_user(session, "approval@example.com")
        action_spec = {
            "id": "a4",
            "domain": "files",
            "action": "export",
            "args": {"path": "source.txt", "target_dir": "C:/tmp", "overwrite": True},
            "risk_tier": 2,
            "created_at": "2026-03-01T00:00:00Z",
        }
        task = cognitive_loop.run_for_action(session, user, "export file", action_spec, {}, risk_tier=2)
        session.commit()
        run = session.query(models.TaskRun).filter(models.TaskRun.task_id == task.id).order_by(models.TaskRun.id.desc()).first()
        assert run is not None
        assert run.status == models.TaskStatus.AWAITING_APPROVAL
        approvals = (
            session.query(models.ApprovalRequest)
            .filter(models.ApprovalRequest.task_id == task.id, models.ApprovalRequest.user_id == user.id)
            .all()
        )
        assert approvals
