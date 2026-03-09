import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./verify_learning_e2e.db"

from libs.core import learning_loop, models
from libs.core.database import Base, SessionLocal, engine
from libs.core.world import resolver


def main() -> None:
    db_file = Path("./verify_learning_e2e.db")
    if db_file.exists():
        db_file.unlink()
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as session:
        user = models.User(email="verify-learning@example.com", hashed_password="x", role=models.UserRole.OWNER, is_active=True)
        session.add(user)
        session.flush()

        # Trigger correction -> learning item + adjustment
        adj = learning_loop.create_from_user_correction(session, user, "nein, so nicht, du meinst mein Profil")
        assert adj is not None

        # Seed ambiguous files
        a = models.FileAsset(
            sha256="a" * 64,
            original_path="C:/docs/invoice.pdf",
            stored_path="C:/docs/invoice.pdf",
            mime="application/pdf",
            size=10,
            owner_user_id=user.id,
        )
        b = models.FileAsset(
            sha256="b" * 64,
            original_path="C:/docs/invoice_final.pdf",
            stored_path="C:/docs/invoice_final.pdf",
            mime="application/pdf",
            size=10,
            owner_user_id=user.id,
        )
        session.add(a)
        session.add(b)
        session.flush()

        baseline = resolver.resolve_query(session, user, "invoice", limit=5)
        baseline_top = (baseline.get("hits") or [{}])[0].get("id")

        item = learning_loop.create_learning_item(
            session,
            user.id,
            models.LearningItemType.FACT_ERROR.value,
            {"reason": "needs_disambiguation"},
            {"preferred_ref": f"file:{b.id}"},
        )
        pref_adj = models.LearningAdjustment(
            user_id=user.id,
            learning_item_id=item.id,
            proposal_json={
                "kind": "disambiguation_preference",
                "tier": 1,
                "query": "invoice",
                "chosen_ref": f"file:{b.id}",
            },
            status=models.LearningAdjustmentStatus.PROPOSED,
        )
        session.add(pref_adj)
        session.flush()

        learning_loop.apply_adjustment(session, user, pref_adj, require_approval=False)
        after_apply = resolver.resolve_query(session, user, "invoice", limit=5)
        applied_top = (after_apply.get("hits") or [{}])[0].get("id")
        assert str(applied_top) == str(b.id)

        learning_loop.rollback_adjustment(session, pref_adj)
        after_rollback = resolver.resolve_query(session, user, "invoice", limit=5)
        rollback_top = (after_rollback.get("hits") or [{}])[0].get("id")
        if baseline_top is not None:
            assert str(rollback_top) == str(baseline_top)

        session.commit()

    print("learning_item_created:", True)
    print("adjustment_auto_or_pending:", adj.status.value if hasattr(adj.status, "value") else str(adj.status))
    print("disambiguation_apply_and_rollback:", True)
    print("PASS")


if __name__ == "__main__":
    main()
