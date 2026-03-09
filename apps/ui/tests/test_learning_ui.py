from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

import httpx
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from apps.ui.app.main import API_URL, app


class MockAsyncClient:
    def __init__(
        self,
        responses: dict[tuple[str, str], httpx.Response],
        recorder: list[tuple[str, str, dict[str, str], dict[str, Any] | None]],
    ):
        self._responses = responses
        self._recorder = recorder

    async def __aenter__(self) -> "MockAsyncClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # pragma: no cover
        return None

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        self._recorder.append(("GET", url, headers or {}, None))
        return self._responses.get(("GET", url), httpx.Response(404, json={}))

    async def post(
        self,
        url: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        self._recorder.append(("POST", url, headers or {}, json))
        return self._responses.get(("POST", url), httpx.Response(404, json={}))


def _response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def test_learning_view_renders_onboarding_question(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("GET", f"{API_URL}/learning/adjustments"): _response([]),
        ("GET", f"{API_URL}/learning/behavior"): _response({}),
        ("GET", f"{API_URL}/learning/goals"): _response([]),
        ("GET", f"{API_URL}/learning/implicit-patterns"): _response([]),
        ("GET", f"{API_URL}/profile/onboarding/questions"): _response(
            {
                "module": "decision_style",
                "next_index": 4,
                "total": 12,
                "completed": False,
                "questions": [
                    {
                        "id": "decision_risk",
                        "module": "decision_style",
                        "order": 5,
                        "question": "Risk?",
                        "answer_type": "choice",
                        "target_field": "risk_profile_json",
                    }
                ],
            }
        ),
        ("GET", f"{API_URL}/profile"): _response({"summary_json": {"top_projects": ["Jarvis"]}}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/learning?device_token=desk-token")

    assert res.status_code == 200
    body = res.text
    assert "Kennenlernprozess" in body
    assert "Naechste Frage" in body
    assert "Risk?" in body
    assert any(item[0] == "GET" and item[1] == f"{API_URL}/profile/onboarding/questions" for item in recorded)


def test_learning_onboarding_answer_posts_to_api(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/profile/onboarding/answer"): _response({"summary_json": {}}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/learning/onboarding/answer?device_token=desk-token",
        data={"question_id": "decision_risk", "answer_text": "mittel"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/learning?status=onboarding_answer_saved"
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/profile/onboarding/answer"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {"question_id": "decision_risk", "answer": "mittel"}


def test_learning_onboarding_answer_requires_text(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def _factory(*args, **kwargs):
        return MockAsyncClient({}, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/learning/onboarding/answer",
        data={"question_id": "decision_risk", "answer_text": ""},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/learning?status=missing_answer"
    assert not recorded
