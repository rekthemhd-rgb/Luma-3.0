import os
from pathlib import Path

TEST_DB_PATH = os.path.abspath("./test_research.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_research.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers import research as research_router
from libs.core.research import WebFetcher

FIXTURES = Path(__file__).parent / "fixtures"


class FixtureFetcher(WebFetcher):
    def search(self, query: str, recency_days: int | None = None, domains: list[str] | None = None):
        html = (FIXTURES / "search.html").read_text()
        return self._parse(html, domains)

    def open(self, url: str) -> str:
        if "source1" in url:
            return (FIXTURES / "source1.html").read_text()
        return (FIXTURES / "source2.html").read_text()

    def _parse(self, html: str, domains):
        from libs.core.research import _parse_search_results
        return _parse_search_results(html, domains)


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "research@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "research@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_research_report_with_citations():
    app.dependency_overrides[research_router.get_fetcher] = lambda: FixtureFetcher()
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post("/research", headers=headers, json={"query": "test query"})
        assert response.status_code == 200
        data = response.json()
        assert "# Summary" in data["summary_md"]
        assert "# Citations" in data["summary_md"]
        assert data["sources_json"]
    app.dependency_overrides.clear()

