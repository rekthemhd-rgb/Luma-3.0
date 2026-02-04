import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from apps.vision.app import main as vision_main


class DummyResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code


def test_camera_ws_rejects_missing_device_token() -> None:
    client = TestClient(vision_main.app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        client.websocket_connect("/ws/camera")
    assert exc_info.value.code == 1008


def test_camera_ws_rejects_invalid_device_token(monkeypatch) -> None:
    async def fake_get(self, url, headers=None, timeout=5.0):
        return DummyResponse(401)

    monkeypatch.setattr(vision_main.httpx.AsyncClient, "get", fake_get)
    client = TestClient(vision_main.app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        client.websocket_connect("/ws/camera?device_token=bad-token")
    assert exc_info.value.code == 1008


def test_camera_ws_accepts_valid_device_token(monkeypatch) -> None:
    async def fake_get(self, url, headers=None, timeout=5.0):
        return DummyResponse(200)

    monkeypatch.setattr(vision_main.httpx.AsyncClient, "get", fake_get)
    client = TestClient(vision_main.app)
    with client.websocket_connect("/ws/camera?device_token=ok-token") as websocket:
        websocket.close()
