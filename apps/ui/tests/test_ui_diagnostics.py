from __future__ import annotations

from typing import Any

import httpx
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient

from apps.ui.app.main import API_URL, app


class MockAsyncClient:
    def __init__(self, responses: dict[tuple[str, str], httpx.Response], recorder: list[tuple[str, str, dict[str, str]]]):
        self._responses = responses
        self._recorder = recorder

    async def __aenter__(self) -> "MockAsyncClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - nothing to clean up
        return None

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        self._recorder.append(("GET", url, headers or {}))
        return self._responses.get(("GET", url), httpx.Response(404, json={}))

    async def post(
        self,
        url: str,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        self._recorder.append(("POST", url, headers or {}))
        return self._responses.get(("POST", url), httpx.Response(200, json={"status": "ok"}))


def _response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def test_diagnostics_apply_adaptive_policy_redirects_ok(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/diagnostics/adaptive-policy/apply"): _response({"status": "applied"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/diagnostics/adaptive-policy/apply?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/diagnostics?adaptive_apply=ok"
    assert recorded
    method, url, headers = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/diagnostics/adaptive-policy/apply"
    assert headers.get("X-Device-Token") == "desk-token"


def test_diagnostics_reset_adaptive_policy_redirects_ok(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/diagnostics/adaptive-policy/reset"): _response({"status": "reset", "removed": 2}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/diagnostics/adaptive-policy/reset?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/diagnostics?adaptive_apply=reset_ok"
    assert recorded
    method, url, headers = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/diagnostics/adaptive-policy/reset"
    assert headers.get("X-Device-Token") == "desk-token"


def test_diagnostics_review_now_redirects_queued(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/diagnostics/adaptive-policy/review-now"): _response({"status": "queued"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/diagnostics/adaptive-policy/review-now?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/diagnostics?adaptive_apply=review_queued"
    assert recorded
    method, url, headers = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/diagnostics/adaptive-policy/review-now"
    assert headers.get("X-Device-Token") == "desk-token"


def test_diagnostics_review_now_redirects_disabled(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/diagnostics/adaptive-policy/review-now"): _response({"status": "disabled"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/diagnostics/adaptive-policy/review-now?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/diagnostics?adaptive_apply=review_disabled"


def test_diagnostics_view_renders_pc_control_status(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("GET", f"{API_URL}/diagnostics"): _response(
            {
                "generated_at": "2026-03-07T10:00:00",
                "service_health": {"api": "ok", "database": {"ok": True}},
                "connectors": {},
                "missing": [],
                "device_tokens": {},
                "rate_limiting": {"enabled": True, "backend": "memory"},
                "retention": {},
                "wakeword": {"window_seconds": 15, "devices": []},
                "pc_control": {
                    "configured": True,
                    "agent_reachable": False,
                    "agent_status_code": 502,
                    "agent_error": "health_status_502",
                    "plan_allowed_actions": ["open_url", "wait"],
                    "plan_max_steps": 25,
                },
                "autonomy_operational_readiness": {"kpis": {}, "alerts": [], "release_gates": {"pass": True, "checks": []}},
            }
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/diagnostics?device_token=desk-token")

    assert res.status_code == 200
    body = res.text
    assert "PC Control" in body
    assert "Agent Reachable" in body
    assert "health_status_502" in body


def test_diagnostics_reset_pc_fallback_redirects_ok(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/diagnostics/pc-control/fallback/reset"): _response({"status": "reset"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/diagnostics/pc-control/fallback/reset?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/diagnostics?adaptive_apply=pc_fallback_reset_ok"
    assert recorded
    method, url, headers = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/diagnostics/pc-control/fallback/reset"
    assert headers.get("X-Device-Token") == "desk-token"
