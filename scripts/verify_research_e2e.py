import os
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
if not (ROOT / "apps" / "api").exists() and (ROOT / "app").exists():
    ROOT = ROOT.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./verify_research_e2e.db"

from libs.core import cognitive_loop, models
from libs.core.database import Base, SessionLocal, engine


class MockProvider:
    def query_web(self, query: str) -> list[dict[str, str]]:
        return [
            {
                "title": "SEC official update",
                "url": "https://www.sec.gov/news/press-release",
                "snippet": "Official market update",
                "domain": "sec.gov",
            },
            {
                "title": "Developer docs",
                "url": "https://developer.microsoft.com/en-us/",
                "snippet": "Primary technical docs",
                "domain": "developer.microsoft.com",
            },
        ]


def main() -> None:
    db_file = Path("./verify_research_e2e.db")
    if db_file.exists():
        db_file.unlink()
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as session:
        user = models.User(email="verify-research@example.com", hashed_password="x", role=models.UserRole.OWNER, is_active=True)
        session.add(user)
        session.flush()

        action_spec = {
            "id": "verify-research-action",
            "domain": "system",
            "action": "status",
            "args": {},
            "intent_confidence": 0.41,
            "created_at": "2026-03-01T00:00:00Z",
        }

        request_text = "latest system status and current update"
        task = cognitive_loop.run_for_action(
            session,
            user,
            request_text,
            action_spec,
            context_bundle={"current_message": request_text},
            risk_tier=1,
            research_provider=MockProvider(),
        )
        session.commit()

        plan_steps = ((task.plan_json or {}).get("plan") or {}).get("steps") or []
        research = (task.goal_payload or {}).get("research") or {}
        execution = (task.goal_payload or {}).get("execution") or {}

        assert any(step.get("tool") == "research.web" for step in plan_steps), "research step missing"
        assert research.get("citations"), "citations missing"
        assert str(execution.get("status") or "").lower() == "ok", "execution not ok"

        print("plan_has_research_step:", True)
        print("citations_count:", len(research.get("citations") or []))
        print("execution_status:", execution.get("status"))
        print("PASS")


if __name__ == "__main__":
    main()
