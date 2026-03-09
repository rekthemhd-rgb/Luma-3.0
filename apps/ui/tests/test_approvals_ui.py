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

    async def __aexit__(self, exc_type, exc, tb) -> None:  # pragma: no cover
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


def test_approval_approve_redirects_with_fallback_recovery_feedback(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/approvals/7/approve"): _response(
            {
                "status": "approved",
                "execution_feedback": {
                    "kind": "pc_control_action",
                    "fallback_recovered": True,
                    "fallback_active": False,
                },
            }
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post("/approvals/7/approve?device_token=desk-token", follow_redirects=False)

    assert res.status_code == 303
    assert res.headers["location"] == "/approvals?approval_feedback=pc_fallback_recovered"
    assert recorded
    method, url, headers = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/approvals/7/approve"
    assert headers.get("X-Device-Token") == "desk-token"


def test_approval_approve_redirects_back_to_desk_with_feedback(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/approvals/11/approve"): _response(
            {
                "status": "approved",
                "execution_feedback": {
                    "kind": "pc_control_action",
                    "fallback_recovered": True,
                },
            }
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/approvals/11/approve?device_token=desk-token",
        headers={"referer": "http://testserver/desk?device_token=desk-token"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/desk?device_token=desk-token&approval_feedback=pc_fallback_recovered"


def test_approval_reject_redirects_back_to_desk_with_feedback(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/approvals/12/reject"): _response({"status": "rejected"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/approvals/12/reject?device_token=desk-token",
        data={"reason": "desk_reject"},
        headers={"referer": "http://testserver/desk?device_token=desk-token"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/desk?device_token=desk-token&approval_feedback=rejected"


def test_approval_approve_htmx_renders_desk_cards_partial(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/approvals/13/approve"): _response(
            {
                "status": "approved",
                "execution_feedback": {
                    "kind": "pc_control_action",
                    "fallback_recovered": True,
                },
            }
        ),
        ("GET", f"{API_URL}/hud/cards"): _response([]),
        ("GET", f"{API_URL}/approvals"): _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/approvals/13/approve?device_token=desk-token",
        headers={
            "referer": "http://testserver/desk?device_token=desk-token",
            "hx-request": "true",
            "hx-current-url": "http://testserver/desk?device_token=desk-token",
        },
        follow_redirects=False,
    )

    assert res.status_code == 200
    assert "PC fallback recovered. Ask-first lock cleared." in res.text
    assert ("GET", f"{API_URL}/hud/cards", {"X-Device-Token": "desk-token"}) in recorded
    assert ("GET", f"{API_URL}/approvals", {"X-Device-Token": "desk-token"}) in recorded


def test_approval_reject_htmx_renders_desk_cards_partial(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("POST", f"{API_URL}/approvals/14/reject"): _response({"status": "rejected"}),
        ("GET", f"{API_URL}/hud/cards"): _response([]),
        ("GET", f"{API_URL}/approvals"): _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/approvals/14/reject?device_token=desk-token",
        data={"reason": "desk_reject"},
        headers={
            "referer": "http://testserver/desk?device_token=desk-token",
            "hx-request": "true",
            "hx-current-url": "http://testserver/desk?device_token=desk-token",
        },
        follow_redirects=False,
    )

    assert res.status_code == 200
    assert "Approval rejected." in res.text
    assert ("GET", f"{API_URL}/hud/cards", {"X-Device-Token": "desk-token"}) in recorded
    assert ("GET", f"{API_URL}/approvals", {"X-Device-Token": "desk-token"}) in recorded


def test_approvals_view_renders_fallback_recovered_feedback(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str]]] = []
    responses = {
        ("GET", f"{API_URL}/approvals/pending"): _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/approvals?device_token=desk-token&approval_feedback=pc_fallback_recovered")

    assert res.status_code == 200
    assert "PC fallback recovered. Ask-first lock has been cleared." in res.text
    assert recorded
    method, url, headers = recorded[0]
    assert method == "GET"
    assert url == f"{API_URL}/approvals/pending"
    assert headers.get("X-Device-Token") == "desk-token"
