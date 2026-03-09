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


def test_desk_pc_action_requests_approval(monkeypatch):
    recorded: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []
    responses = {
        ("POST", f"{API_URL}/pc-control/request"): _response(
            {"status": "pending_approval", "approval_id": 55, "action_type": "pc_control_action"}
        )
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.post(
        "/desk/pc-action?device_token=desk-token",
        headers={"referer": "/desk"},
        data={
            "action": "open_url",
            "params_json": '{"url":"http://localhost:3000"}',
            "summary_md": "Open Jarvis Control Room",
        },
        follow_redirects=False,
    )

    assert res.status_code == 303
    assert res.headers["location"] == "/desk"
    assert recorded
    method, url, headers, payload = recorded[0]
    assert method == "POST"
    assert url == f"{API_URL}/pc-control/request"
    assert headers.get("X-Device-Token") == "desk-token"
    assert payload == {
        "action": "open_url",
        "params": {"url": "http://localhost:3000"},
        "summary_md": "Open Jarvis Control Room",
    }

