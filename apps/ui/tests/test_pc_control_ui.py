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
    def __init__(
        self,
        responses: dict[tuple[str, str], httpx.Response],
        recorder: list[tuple[str, str, dict[str, str], dict[str, Any] | None]],
    ):
        self._responses = responses
        self._recorder = recorder

    async def __aenter__(self) -> "MockAsyncClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - nothing to clean up
        return None

    async def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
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


def test_pc_control_request_redirects_with_approval_id(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/pc-control/request"): _response(
            {"status": "pending_approval", "approval_id": 42, "action_type": "pc_control_action"}
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/request?device_token=desk-token",
        data={
            "action": "open_url",
            "params_json": '{"url":"https://example.com"}',
            "summary_md": "Open test URL",
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=pending_approval&approval_id=42"
    assert recorded
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/pc-control/request"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {
        "action": "open_url",
        "params": {"url": "https://example.com"},
        "summary_md": "Open test URL",
    }


def test_pc_control_request_rejects_invalid_json(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def _factory(*args, **kwargs):
        return MockAsyncClient({}, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/request",
        data={"action": "type", "params_json": "{invalid", "summary_md": ""},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=invalid_params_json"
    assert not recorded


def test_pc_control_view_renders_state(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("GET", f"{API_URL}/pc-control/state"): _response(
            {
                "status": "ok",
                "pointer": {"x": 100, "y": 220},
                "screen": {"width": 1920, "height": 1080},
                "foreground_window_title": "Browser",
            }
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/pc-control?device_token=desk-token")

    assert res.status_code == 200
    body = res.text
    assert "Live State" in body
    assert "Foreground Window" in body
    assert "Browser" in body
    assert "Natural Command Chips" in body
    assert "Open Spotify" in body
    assert recorded
    method, url, headers, _payload = recorded[0]
    assert method == "GET"
    assert url == f"{API_URL}/pc-control/state"
    assert headers.get("X-Device-Token") == "desk-token"


def test_pc_control_natural_command_posts_to_assistant_command(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/assistant-command"): _response({"id": 1, "status": "ok"}),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/natural?device_token=desk-token",
        data={"command": "Open Spotify"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=natural_sent"
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/assistant-command"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {"text": "Open Spotify"}


def test_pc_control_plan_request_redirects_with_approval_id(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/pc-control/plan/request"): _response(
            {"status": "pending_approval", "approval_id": 77, "action_type": "pc_control_plan"}
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    steps_json = '[{"action":"open_url","params":{"url":"https://example.com"}}]'
    res = client.post(
        "/pc-control/plan/request?device_token=desk-token",
        data={"steps_json": steps_json, "summary_md": "Plan test", "rollback_on_failure": "true"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=plan_pending_approval&approval_id=77"
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/pc-control/plan/request"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {
        "steps": [{"action": "open_url", "params": {"url": "https://example.com"}}],
        "summary_md": "Plan test",
        "rollback_on_failure": True,
    }


def test_pc_control_plan_request_rejects_invalid_json(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def _factory(*args, **kwargs):
        return MockAsyncClient({}, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/plan/request",
        data={"steps_json": "{broken", "summary_md": ""},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=invalid_steps_json"
    assert not recorded


def test_pc_control_plan_simulate_redirects_with_status(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/pc-control/plan/simulate"): _response(
            {"status": "simulated", "steps": [{"index": 0, "status": "simulated"}]}
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/plan/simulate?device_token=desk-token",
        data={"steps_json": '[{"action":"open_url","params":{"url":"https://example.com"}}]', "rollback_on_failure": "true"},
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=plan_simulated_1"
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/pc-control/plan/simulate"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {
        "steps": [{"action": "open_url", "params": {"url": "https://example.com"}}],
        "rollback_on_failure": True,
    }


def test_pc_control_plan_request_applies_global_preconditions(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/pc-control/plan/request"): _response(
            {"status": "pending_approval", "approval_id": 79, "action_type": "pc_control_plan"}
        ),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/plan/request?device_token=desk-token",
        data={
            "steps_json": '[{"action":"open_url","params":{"url":"https://example.com"}}]',
            "global_preconditions_json": '{"window_title_contains":"Chrome"}',
            "summary_md": "Plan with guardrail",
            "rollback_on_failure": "true",
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=plan_pending_approval&approval_id=79"
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/pc-control/plan/request"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {
        "steps": [
            {
                "action": "open_url",
                "params": {"url": "https://example.com"},
                "preconditions": {"window_title_contains": "Chrome"},
            }
        ],
        "summary_md": "Plan with guardrail",
        "rollback_on_failure": True,
    }


def test_pc_control_plan_request_rejects_invalid_preconditions_json(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def _factory(*args, **kwargs):
        return MockAsyncClient({}, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/pc-control/plan/request",
        data={
            "steps_json": '[{"action":"wait","params":{"ms":200}}]',
            "global_preconditions_json": "{broken",
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/pc-control?status=invalid_preconditions_json"
    assert not recorded
