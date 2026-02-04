import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import numpy as np
import pytest

os.environ.setdefault("DESKCAM_DEVICE_TOKEN", "deskcam-test-token")
os.environ.setdefault("DESKCAM_AUTO_START", "false")

from apps.deskcam.app.main import DeskCamConfig, DeskCamService


class FakeCapture:
    def __init__(self, frames: list[np.ndarray]) -> None:
        self._frames = list(frames)
        self.released = False

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV compatibility
        return True

    def read(self) -> tuple[bool, np.ndarray | None]:
        if not self._frames:
            return False, None
        return True, self._frames.pop(0)

    def release(self) -> None:
        self.released = True


class FakeWebSocket:
    def __init__(self, url: str) -> None:
        self.url = url
        self.sent: list[bytes] = []

    async def send(self, data: bytes) -> None:
        assert isinstance(data, (bytes, bytearray))
        self.sent.append(bytes(data))

    async def close(self) -> None:
        return None


class DeskCamApiMock:
    def __init__(self) -> None:
        self.session_id = 11
        self.start_calls = 0
        self.stop_calls = 0
        self.snapshot_calls: list[dict[str, Any]] = []
        self.approvals_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/vision/device/session/start":
            self.start_calls += 1
            return httpx.Response(
                200,
                json={
                    "session_id": self.session_id,
                    "status": "active",
                    "started_at": "2026-01-01T00:00:00",
                },
            )
        if request.method == "POST" and path == "/vision/device/session/stop":
            self.stop_calls += 1
            return httpx.Response(200, json={"id": self.session_id, "status": "stopped"})
        if request.method == "GET" and path == f"/vision/device/session/{self.session_id}/snapshot/approvals":
            self.approvals_calls += 1
            return httpx.Response(
                200,
                json=[
                    {
                        "id": 42,
                        "status": "approved",
                        "action_type": "vision_snapshot",
                        "action_payload_json": {"session_id": self.session_id},
                        "summary_md": "Save snapshot",
                        "created_at": "2026-01-01T00:00:00",
                    }
                ],
            )
        if request.method == "POST" and path == f"/vision/session/{self.session_id}/snapshot":
            data = json.loads(request.content.decode("utf-8"))
            assert data["approval_id"] == 42
            assert data["image_base64"]
            self.snapshot_calls.append(data)
            return httpx.Response(
                200,
                json={
                    "id": 7,
                    "session_id": self.session_id,
                    "user_id": 1,
                    "ts": data["ts"],
                    "image_path": "vision_snapshots/mock.jpg",
                },
            )
        return httpx.Response(404, json={"detail": f"Unhandled path: {path}"})


@pytest.mark.anyio
async def test_deskcam_streams_frames_and_stores_snapshot_on_approval() -> None:
    frames = [
        np.full((16, 16, 3), 120, dtype=np.uint8),
        np.full((16, 16, 3), 200, dtype=np.uint8),
    ]
    capture = FakeCapture(frames)
    api_mock = DeskCamApiMock()
    transport = httpx.MockTransport(api_mock)
    client = httpx.AsyncClient(base_url="http://deskcam-api", transport=transport, timeout=5.0)

    websocket_holder: dict[str, FakeWebSocket] = {}

    @asynccontextmanager
    async def fake_ws_factory(url: str) -> AsyncIterator[FakeWebSocket]:
        websocket = FakeWebSocket(url)
        websocket_holder["ws"] = websocket
        yield websocket

    config = DeskCamConfig(
        api_url="http://deskcam-api",
        vision_ws_url="ws://vision.test/ws/camera",
        device_token="deskcam-test-token",
        camera_source=0,
        sample_interval_seconds=0.01,
        snapshot_poll_interval_seconds=0.05,
        jpeg_quality=80,
        auto_start=False,
        startup_timeout_seconds=5.0,
        max_frames=2,
        max_snapshot_polls=2,
    )
    service = DeskCamService(
        config,
        client=client,
        capture_factory=lambda _: capture,
        ws_factory=fake_ws_factory,
    )

    session_id = await service.start()
    assert session_id == api_mock.session_id

    await service.wait_for_completion()
    await service.stop()
    await client.aclose()

    websocket = websocket_holder["ws"]
    assert websocket.url.endswith(f"session_id={api_mock.session_id}")
    assert len(websocket.sent) == 2
    assert api_mock.start_calls == 1
    assert api_mock.approvals_calls >= 1
    assert len(api_mock.snapshot_calls) == 1
    assert api_mock.stop_calls == 1
    assert capture.released is True
