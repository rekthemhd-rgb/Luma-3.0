import os
from pathlib import Path

DB_PATH = Path("./test_learning_loop.db")
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_learning_loop.db"

from libs.core import learning_loop, models
from libs.core.database import Base, SessionLocal, engine
from libs.core.world import resolver

Base.metadata.create_all(bind=engine)


def _make_user(session, email: str) -> models.User:
    user = models.User(email=email, hashed_password="x", role=models.UserRole.OWNER, is_active=True)
    session.add(user)
    session.flush()
    return user


def _seed_two_files(session, user_id: int) -> tuple[int, int]:
    a = models.FileAsset(
        sha256="a" * 64,
        original_path="C:/docs/project_report.txt",
        stored_path="C:/docs/project_report.txt",
        mime="text/plain",
        size=10,
        owner_user_id=user_id,
    )
    b = models.FileAsset(
        sha256="b" * 64,
        original_path="C:/docs/project_report_v2.txt",
        stored_path="C:/docs/project_report_v2.txt",
        mime="text/plain",
        size=10,
        owner_user_id=user_id,
    )
    session.add(a)
    session.add(b)
    session.flush()
    return a.id, b.id


def test_correction_creates_learning_item_and_adjustment():
    with SessionLocal() as session:
        user = _make_user(session, "corr@example.com")
        adjustment = learning_loop.create_from_user_correction(
            session,
            user,
            "nein, falsch, du meinst eigentlich mein Profil",
            context={"source": "assistant"},
        )
        session.commit()

        assert adjustment is not None
        item = session.get(models.LearningItem, adjustment.learning_item_id)
        assert item is not None
        assert item.type == models.LearningItemType.USER_CORRECTION


def test_failure_creates_learning_item_and_adjustment_proposal():
    with SessionLocal() as session:
        user = _make_user(session, "fail@example.com")
        adjustment = learning_loop.create_from_failure(
            session,
            user,
            {"domain": "files", "action": "open", "args": {"path": "x"}},
            "verify_failed",
            evidence={"reason": "verify_failed"},
        )
        session.commit()

        item = session.get(models.LearningItem, adjustment.learning_item_id)
        assert item is not None
        assert item.type in {models.LearningItemType.EXECUTION_FAILURE, models.LearningItemType.FACT_ERROR}
        assert adjustment.proposal_json


def test_tier2_adjustment_requires_approval_request():
    with SessionLocal() as session:
        user = _make_user(session, "tier2@example.com")
        adjustment = learning_loop.create_from_user_correction(session, user, "so nicht")
        session.commit()
        assert adjustment is not None
        assert adjustment.status == models.LearningAdjustmentStatus.AWAITING_APPROVAL
        approvals = (
            session.query(models.ApprovalRequest)
            .filter(
                models.ApprovalRequest.user_id == user.id,
                models.ApprovalRequest.action_type == "learning_adjustment_apply",
            )
            .all()
        )
        assert approvals


def test_apply_and_rollback_disambiguation_changes_resolver_behavior():
    with SessionLocal() as session:
        user = _make_user(session, "resolve@example.com")
        file_a, file_b = _seed_two_files(session, user.id)

        baseline = resolver.resolve_query(session, user, "project report", limit=5)
        baseline_top = (baseline.get("hits") or [{}])[0].get("id")

        item = learning_loop.create_learning_item(
            session,
            user.id,
            models.LearningItemType.FACT_ERROR.value,
            {"reason": "needs_disambiguation"},
            {"preferred_ref": f"file:{file_b}"},
        )
        adjustment = models.LearningAdjustment(
            user_id=user.id,
            learning_item_id=item.id,
            proposal_json={
                "kind": "disambiguation_preference",
                "tier": 1,
                "query": "project report",
                "chosen_ref": f"file:{file_b}",
            },
            status=models.LearningAdjustmentStatus.PROPOSED,
        )
        session.add(adjustment)
        session.flush()

        learning_loop.apply_adjustment(session, user, adjustment, require_approval=False)
        after_apply = resolver.resolve_query(session, user, "project report", limit=5)
        applied_top = (after_apply.get("hits") or [{}])[0].get("id")
        assert str(applied_top) == str(file_b)

        learning_loop.rollback_adjustment(session, adjustment)
        after_rollback = resolver.resolve_query(session, user, "project report", limit=5)
        rollback_top = (after_rollback.get("hits") or [{}])[0].get("id")

        if baseline_top is not None:
            assert str(rollback_top) == str(baseline_top)
        session.commit()
