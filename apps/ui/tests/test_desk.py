from __future__ import annotations

from typing import Any

import httpx
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi.testclient import TestClient

from apps.ui.app import main as ui_main
from apps.ui.app.main import API_URL, app


class MockAsyncClient:
    def __init__(self, responses: dict[str, httpx.Response], recorder: list[tuple[str, dict[str, str]]]):
        self._responses = responses
        self._recorder = recorder

    async def __aenter__(self) -> "MockAsyncClient":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:  # pragma: no cover - nothing to clean up
        return None

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        self._recorder.append((url, headers or {}))
        return self._responses.get(url, httpx.Response(404, json={}))

    async def post(self, url: str, json: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> httpx.Response:
        self._recorder.append((url, headers or {}))
        return self._responses.get(url, httpx.Response(200, json={"status": "ok"}))



def _response(payload: Any, status_code: int = 200) -> httpx.Response:
    return httpx.Response(status_code=status_code, json=payload)


def test_desk_surface_renders_panels(monkeypatch):
    recorded: list[tuple[str, dict[str, str]]] = []
    responses = {
        f"{API_URL}/hud/cards": _response([
            {"id": 1, "card_type": "attention", "priority": 90, "payload_json": {"title": "Focus block"}},
        ]),
        f"{API_URL}/approvals": _response([
            {"id": 7, "action_type": "dev_run", "summary_md": "Run `pytest`"},
        ]),
        f"{API_URL}/planning/today": _response(
            {
                "events": [
                    {
                        "event_id": "evt-1",
                        "title": "Design review",
                        "start": "2026-01-25T10:00:00Z",
                        "location": "Lab",
                        "leave_by_time": "2026-01-25T09:40:00Z",
                        "eta_minutes": 15,
                        "late_risk": "low",
                    }
                ],
                "questions": ["Bring the prototype?"],
                "adjustments": [],
            }
        ),
        f"{API_URL}/dev/projects": _response([
            {"id": 2, "name": "Desk Surface", "stack": "fastapi"},
        ]),
        f"{API_URL}/dev/patches": _response([
            {"id": 3, "status": "pending", "project_id": 2, "files_json": [], "diff": ""},
        ]),
        f"{API_URL}/smarthome/scenes": _response([
            {"entity_id": "scene.focus", "name": "Focus"},
        ]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/desk")

    assert res.status_code == 200
    body = res.text
    assert "Desk Surface" in body
    assert "Live Cards" in body
    assert "Today Timeline" in body
    assert "Dev Panel" in body
    assert "Quick Actions" in body
    assert "Focus block" in body
    assert "Design review" in body
    assert "Start Desk Vision" in body
    assert "Open PC Control Console" in body
    assert "Natural PC Intent Chips" in body
    assert "Open Spotify" in body
    assert "Close Spotify" in body
    assert "/approvals/7/approve" in body
    assert "/approvals/7/reject" in body


def test_desk_surface_accepts_device_token(monkeypatch):
    recorded: list[tuple[str, dict[str, str]]] = []
    responses = {
        f"{API_URL}/hud/cards": _response([]),
        f"{API_URL}/approvals": _response([]),
        f"{API_URL}/planning/today": _response({"events": [], "questions": [], "adjustments": []}),
        f"{API_URL}/dev/projects": _response([]),
        f"{API_URL}/dev/patches": _response([]),
        f"{API_URL}/smarthome/scenes": _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    device_token = "desk-token"
    res = client.get(f"/desk?device_token={device_token}")

    assert res.status_code == 200
    auth_headers = [headers for _, headers in recorded if headers]
    assert auth_headers
    assert auth_headers[0].get("X-Device-Token") == device_token


def test_desk_surface_renders_approval_feedback(monkeypatch):
    recorded: list[tuple[str, dict[str, str]]] = []
    responses = {
        f"{API_URL}/hud/cards": _response([]),
        f"{API_URL}/approvals": _response([]),
        f"{API_URL}/planning/today": _response({"events": [], "questions": [], "adjustments": []}),
        f"{API_URL}/dev/projects": _response([]),
        f"{API_URL}/dev/patches": _response([]),
        f"{API_URL}/smarthome/scenes": _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/desk?approval_feedback=pc_fallback_recovered")

    assert res.status_code == 200
    assert "PC fallback recovered. Ask-first lock cleared." in res.text


def test_desk_surface_approval_actions_keep_device_token(monkeypatch):
    recorded: list[tuple[str, dict[str, str]]] = []
    responses = {
        f"{API_URL}/hud/cards": _response([]),
        f"{API_URL}/approvals": _response([{"id": 9, "action_type": "pc_control_action", "summary_md": "Open URL"}]),
        f"{API_URL}/planning/today": _response({"events": [], "questions": [], "adjustments": []}),
        f"{API_URL}/dev/projects": _response([]),
        f"{API_URL}/dev/patches": _response([]),
        f"{API_URL}/smarthome/scenes": _response([]),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/desk?device_token=desk-token")

    assert res.status_code == 200
    body = res.text
    assert "/approvals/9/approve?device_token=desk-token" in body
    assert "/approvals/9/reject?device_token=desk-token" in body
    assert 'hx-post="/approvals/9/approve?device_token=desk-token"' in body
    assert 'hx-post="/approvals/9/reject?device_token=desk-token"' in body
    assert 'hx-target="closest section"' in body



def test_desk_pointer_state_proxy(monkeypatch):
    recorded: list[tuple[str, dict[str, str]]] = []
    responses = {
        "http://deskcam:8000/pointer/state": _response({
            "enabled": True,
            "active": True,
            "x": 0.5,
            "y": 0.4,
            "tap": False,
            "updated_at": "2025-01-01T00:00:00Z",
        }),
    }

    def _factory(*args, **kwargs):
        return MockAsyncClient(responses, recorded)

    monkeypatch.chdir(REPO_ROOT / "apps/ui")
    monkeypatch.setattr(ui_main, "DESKCAM_URL", "http://deskcam:8000")
    monkeypatch.setattr(httpx, "AsyncClient", _factory)

    client = TestClient(app)
    res = client.get("/desk/pointer/state")

    assert res.status_code == 200
    payload = res.json()
    assert payload["enabled"] is True
    assert payload["active"] is True
    assert payload["x"] == 0.5
