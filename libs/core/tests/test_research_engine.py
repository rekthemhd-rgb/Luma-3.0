import os
from pathlib import Path

DB_PATH = Path("./test_research_engine.db")
if DB_PATH.exists():
    DB_PATH.unlink()
os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_research_engine.db"

from libs.core import cognitive_loop, models, research_engine
from libs.core.database import Base, SessionLocal, engine

Base.metadata.create_all(bind=engine)


class MockProvider:
    def __init__(self, results: list[dict[str, str]]):
        self._results = results

    def query_web(self, query: str) -> list[dict[str, str]]:
        return list(self._results)


class FailingProvider:
    def query_web(self, query: str) -> list[dict[str, str]]:
        raise RuntimeError("provider should not be used")


def _make_user(session, email: str) -> models.User:
    user = models.User(email=email, hashed_password="x", role=models.UserRole.OWNER, is_active=True)
    session.add(user)
    session.flush()
    return user


def _make_task(session) -> models.Task:
    task = models.Task(name="assistant_command", description="test", goal_type="assistant_command", confirmed=True)
    session.add(task)
    session.flush()
    return task


def test_uncertainty_triggers_research_step():
    spec = {
        "id": "a1",
        "domain": "world",
        "action": "query",
        "args": {"query": "latest CEO"},
        "intent_confidence": 0.4,
    }
    plan = cognitive_loop.build_plan("latest CEO of OpenAI", {}, {}, spec, risk_tier=1)
    assert any(step.tool == "research.web" for step in plan.steps)


def test_ranking_prefers_high_trust_domains():
    ranked = research_engine.rank_sources(
        [
            {"title": "Forum rumor", "url": "https://reddit.com/r/x", "snippet": "...", "domain": "reddit.com"},
            {"title": "Official", "url": "https://www.sec.gov/news", "snippet": "...", "domain": "sec.gov"},
            {"title": "Docs", "url": "https://developer.microsoft.com/x", "snippet": "...", "domain": "developer.microsoft.com"},
        ]
    )
    assert ranked
    assert ranked[0]["domain"].endswith(".gov")


def test_citations_are_stored_in_report_and_memory(monkeypatch):
    monkeypatch.setattr(
        "libs.core.research_engine._fetch_page_text",
        lambda url: "The current CEO is listed on the official page.",
    )
    with SessionLocal() as session:
        user = _make_user(session, "research-store@example.com")
        task = _make_task(session)
        provider = MockProvider(
            [
                {
                    "title": "Official filing",
                    "url": "https://www.sec.gov/company",
                    "snippet": "CEO statement",
                    "domain": "sec.gov",
                }
            ]
        )
        outcome = research_engine.run_research_and_store(
            session,
            user.id,
            task.id,
            "current CEO",
            provider=provider,
        )
        session.commit()

        assert outcome.status == "ok"
        assert outcome.citations

        report = session.get(models.ResearchReport, outcome.report_id)
        assert report is not None
        assert isinstance(report.sources_json, list) and report.sources_json

        memory = (
            session.query(models.MemoryItem)
            .filter(models.MemoryItem.user_id == user.id, models.MemoryItem.source == "research_engine")
            .order_by(models.MemoryItem.id.desc())
            .first()
        )
        assert memory is not None
        assert "# Citations" in (memory.content or "")


def test_later_query_reuses_stored_research(monkeypatch):
    monkeypatch.setattr(
        "libs.core.research_engine._fetch_page_text",
        lambda url: "Latest law update from official source.",
    )
    with SessionLocal() as session:
        user = _make_user(session, "research-reuse@example.com")
        task = _make_task(session)
        provider = MockProvider(
            [
                {
                    "title": "Official law page",
                    "url": "https://europa.eu/law/update",
                    "snippet": "Law update",
                    "domain": "europa.eu",
                }
            ]
        )
        first = research_engine.run_research_and_store(session, user.id, task.id, "latest law update", provider=provider)
        session.commit()
        assert first.status == "ok"

        reused = research_engine.run_research_and_store(
            session,
            user.id,
            task.id,
            "current law update",
            provider=FailingProvider(),
        )
        assert reused.status == "ok"
        assert reused.reused is True
