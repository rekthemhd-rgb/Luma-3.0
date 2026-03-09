import hashlib
import os
from pathlib import Path
import sys
from datetime import datetime

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
if not (ROOT / "apps" / "api").exists() and (ROOT / "app").exists():
    ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DB_PATH = Path("./verify_cognitive_loop_e2e.db")
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./verify_cognitive_loop_e2e.db"

from libs.core import cognitive_loop, models
from libs.core.database import Base, SessionLocal, engine


def main() -> None:
    Base.metadata.create_all(bind=engine)

    source_dir = ROOT / "scripts" / "tmp_cognitive"
    source_dir.mkdir(parents=True, exist_ok=True)
    source_file = source_dir / "sample_report.txt"
    source_file.write_text("budget plan", encoding="utf-8")
    target_dir = source_dir / "exports"
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / source_file.name
    if target_file.exists():
        target_file.unlink()

    assistant_command = "find file sample_report and export to exports"
    action_spec = {
        "id": "verify-cognitive-action",
        "domain": "files",
        "action": "export",
        "args": {
            "path": source_file.name,
            "target_dir": str(target_dir.resolve()),
            "overwrite": False,
        },
        "risk_tier": 1,
        "created_at": datetime.utcnow().isoformat() + "Z",
    }

    with SessionLocal() as session:
        user = models.User(email="verify-cog@example.com", hashed_password="x", role=models.UserRole.OWNER, is_active=True)
        session.add(user)
        session.flush()

        sha = hashlib.sha256(source_file.read_bytes()).hexdigest()
        asset = models.FileAsset(
            sha256=sha,
            original_path=str(source_file.resolve()),
            stored_path=str(source_file.resolve()),
            mime="text/plain",
            size=source_file.stat().st_size,
            owner_user_id=user.id,
        )
        session.add(asset)
        session.flush()

        task = cognitive_loop.run_for_action(
            session,
            user,
            assistant_command,
            action_spec,
            context_bundle={"current_message": assistant_command},
            risk_tier=1,
        )
        session.commit()

        goal_payload = task.goal_payload or {}
        execution = goal_payload.get("execution") or {}
        execution_run = goal_payload.get("execution_run") or {}

        assert task.plan_json and task.plan_json.get("plan", {}).get("steps"), "missing plan"
        assert goal_payload.get("cognitive_goal"), "missing goal"
        assert execution_run.get("status") == "success", execution_run
        assert str(execution.get("status") or "").lower() == "ok", execution
        assert target_file.exists(), "export output missing"

        print("assistant_command:", assistant_command)
        print("action_spec:", action_spec)
        print("execution_result:", execution)
        print("PASS")


if __name__ == "__main__":
    main()
