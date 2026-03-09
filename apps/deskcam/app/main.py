from __future__ import annotations

import asyncio
import base64
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Any, AsyncIterator, Callable, Protocol

import cv2
import httpx
import numpy as np
import websockets

from .pointer import Calibration, PointerConfig, PointerState, PointerTracker, load_calibration, save_calibration
from fastapi import FastAPI, HTTPException, status

logger = logging.getLogger("jarvis.deskcam")
logging.basicConfig(level=os.getenv("DESKCAM_LOG_LEVEL", "INFO"))


def _parse_camera_source(raw_value: str) -> int | str:
    value = raw_value.strip()
    if not value:
        return 0
    if value.isdigit():
        return int(value)
    return value


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class DeskCamConfig:
    api_url: str
    vision_ws_url: str
    device_token: str | None
    camera_source: int | str
    sample_interval_seconds: float
    snapshot_poll_interval_seconds: float
    jpeg_quality: int
    auto_start: bool
    startup_timeout_seconds: float
    max_frames: int | None
    max_snapshot_polls: int | None
    pointer_enabled: bool
    pointer_color: str
    pointer_min_area: int
    pointer_smoothing: float
    pointer_stable_radius: float
    pointer_hold_ms: int
    pointer_cooldown_ms: int
    calibration_path: str | None

    @classmethod
    def from_env(cls) -> "DeskCamConfig":
        device_token = os.getenv("DESKCAM_DEVICE_TOKEN") or os.getenv("VISION_DEVICE_TOKEN")
        max_frames_raw = os.getenv("DESKCAM_MAX_FRAMES")
        max_snapshot_polls_raw = os.getenv("DESKCAM_MAX_SNAPSHOT_POLLS")
        auto_start = _env_flag("DESKCAM_AUTO_START", True)
        if not device_token:
            auto_start = False
        return cls(
            api_url=os.getenv("API_URL", "http://api:8000"),
            vision_ws_url=os.getenv("VISION_WS_URL", "ws://vision:8000/ws/camera"),
            device_token=device_token,
            camera_source=_parse_camera_source(os.getenv("DESKCAM_CAMERA_SOURCE", "0")),
            sample_interval_seconds=float(os.getenv("DESKCAM_SAMPLE_INTERVAL", "0.75")),
            snapshot_poll_interval_seconds=float(os.getenv("DESKCAM_SNAPSHOT_POLL_INTERVAL", "2.0")),
            jpeg_quality=int(os.getenv("DESKCAM_JPEG_QUALITY", "85")),
            auto_start=auto_start,
            startup_timeout_seconds=float(os.getenv("DESKCAM_STARTUP_TIMEOUT", "20")),
            max_frames=int(max_frames_raw) if max_frames_raw else None,
            max_snapshot_polls=int(max_snapshot_polls_raw) if max_snapshot_polls_raw else None,
            pointer_enabled=_env_flag("DESKCAM_POINTER_ENABLED", False),
            pointer_color=os.getenv("DESKCAM_POINTER_COLOR", "green"),
            pointer_min_area=int(os.getenv("DESKCAM_POINTER_MIN_AREA", "30")),
            pointer_smoothing=float(os.getenv("DESKCAM_POINTER_SMOOTHING", "0.35")),
            pointer_stable_radius=float(os.getenv("DESKCAM_POINTER_STABLE_RADIUS", "0.02")),
            pointer_hold_ms=int(os.getenv("DESKCAM_POINTER_HOLD_MS", "900")),
            pointer_cooldown_ms=int(os.getenv("DESKCAM_POINTER_COOLDOWN_MS", "700")),
            calibration_path=os.getenv("DESKCAM_CALIBRATION_PATH", "/data/deskcam_calibration.json"),
        )


class CameraCapture(Protocol):
    def read(self) -> tuple[bool, np.ndarray | None]:
        ...

    def release(self) -> None:
        ...

    def isOpened(self) -> bool:  # noqa: N802 - OpenCV compatibility
        ...


def _default_capture_factory(source: int | str) -> CameraCapture:
    capture = cv2.VideoCapture(source)
    return capture  # type: ignore[return-value]


@asynccontextmanager
async def _default_ws_factory(url: str) -> AsyncIterator[websockets.WebSocketClientProtocol]:
    websocket = await websockets.connect(url, max_size=None)
    try:
        yield websocket
    finally:
        await websocket.close()


class DeskCamService:
    def __init__(
        self,
        config: DeskCamConfig,
        *,
        client: httpx.AsyncClient | None = None,
        capture_factory: Callable[[int | str], CameraCapture] = _default_capture_factory,
        ws_factory: Callable[[str], AsyncIterator[Any]] = _default_ws_factory,
    ) -> None:
        self.config = config
        self._client = client
        self._capture_factory = capture_factory
        self._ws_factory = ws_factory
        self._session_id: int | None = None
        self._stream_task: asyncio.Task[None] | None = None
        self._snapshot_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._last_frame: np.ndarray | None = None
        self._last_frame_ts: datetime | None = None
        self._processed_approvals: set[int] = set()
        self._lock = asyncio.Lock()
        self._pointer_state: PointerState | None = None
        self._pointer_tracker: PointerTracker | None = None
        if config.pointer_enabled:
            pointer_config = PointerConfig(
                color=config.pointer_color,
                min_area=config.pointer_min_area,
                smoothing=config.pointer_smoothing,
                stable_radius=config.pointer_stable_radius,
                hold_ms=config.pointer_hold_ms,
                cooldown_ms=config.pointer_cooldown_ms,
            )
            calibration = load_calibration(config.calibration_path)
            self._pointer_tracker = PointerTracker(pointer_config, calibration)

    @property
    def session_id(self) -> int | None:
        return self._session_id

    @property
    def last_frame_ts(self) -> datetime | None:
        return self._last_frame_ts

    def pointer_enabled(self) -> bool:
        return self._pointer_tracker is not None

    def pointer_state(self) -> dict[str, Any]:
        if not self._pointer_state:
            return {"active": False, "tap": False, "enabled": self.pointer_enabled()}
        payload = self._pointer_state.to_dict()
        payload["enabled"] = True
        return payload

    def update_calibration(self, calibration: Calibration) -> Calibration:
        if self._pointer_tracker is None:
            return calibration
        self._pointer_tracker.update_calibration(calibration)
        save_calibration(self.config.calibration_path, calibration)
        return self._pointer_tracker.calibration

    def calibration(self) -> Calibration | None:
        if self._pointer_tracker is None:
            return None
        return self._pointer_tracker.calibration

    def is_running(self) -> bool:
        return bool(self._stream_task and not self._stream_task.done())

    async def start(self) -> int:
        async with self._lock:
            if not self.config.device_token:
                raise RuntimeError("Deskcam device token is not configured")
            if self.is_running() and self._session_id is not None:
                return self._session_id
            session_id = await self._start_session()
            self._session_id = session_id
            self._stop_event.clear()
            self._processed_approvals.clear()
            self._stream_task = asyncio.create_task(self._stream_loop(session_id), name="deskcam-stream")
            self._snapshot_task = asyncio.create_task(self._snapshot_loop(session_id), name="deskcam-snapshots")
            return session_id

    async def stop(self) -> None:
        async with self._lock:
            self._stop_event.set()
            tasks = [task for task in (self._stream_task, self._snapshot_task) if task]
            for task in tasks:
                task.cancel()
            for task in tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:  # pragma: no cover - defensive logging path
                    logger.exception("Deskcam task failed during shutdown")
            if self._session_id is not None:
                await self._stop_session(self._session_id)
            self._session_id = None
            self._stream_task = None
            self._snapshot_task = None
            self._last_frame = None
            self._last_frame_ts = None
            self._processed_approvals.clear()
            self._pointer_state = None

    async def wait_for_completion(self) -> None:
        tasks = [task for task in (self._stream_task, self._snapshot_task) if task]
        if tasks:
            await asyncio.gather(*tasks)

    @asynccontextmanager
    async def _client_ctx(self) -> AsyncIterator[httpx.AsyncClient]:
        if self._client is not None:
            yield self._client
            return
        async with httpx.AsyncClient(base_url=self.config.api_url, timeout=15.0) as client:
            yield client

    def _headers(self) -> dict[str, str]:
        if not self.config.device_token:
            raise RuntimeError("Deskcam device token is not configured")
        return {"X-Device-Token": self.config.device_token}

    async def _start_session(self) -> int:
        async with self._client_ctx() as client:
            response = await client.post("/vision/device/session/start", headers=self._headers())
            response.raise_for_status()
            payload = response.json()
            return int(payload["session_id"])

    async def _stop_session(self, session_id: int) -> None:
        async with self._client_ctx() as client:
            response = await client.post(
                "/vision/device/session/stop",
                headers=self._headers(),
                json={"session_id": session_id},
            )
            if response.status_code >= 400:
                logger.warning("Failed to stop deskcam session %s: %s", session_id, response.text)

    async def _stream_loop(self, session_id: int) -> None:
        frame_count = 0
        ws_url = f"{self.config.vision_ws_url}?session_id={session_id}"
        capture = self._capture_factory(self.config.camera_source)
        if not capture or not capture.isOpened():
            capture.release()
            raise RuntimeError(f"Unable to open camera source: {self.config.camera_source}")
        try:
            async with self._ws_factory(ws_url) as websocket:
                while not self._stop_event.is_set():
                    ok, frame = await asyncio.to_thread(capture.read)
                    if not ok or frame is None:
                        await asyncio.sleep(self.config.sample_interval_seconds)
                        continue
                    now = datetime.utcnow()
                    self._last_frame = frame
                    self._last_frame_ts = now
                    if self._pointer_tracker is not None:
                        self._pointer_state = self._pointer_tracker.update(frame, now)
                    jpeg_bytes = self._encode_frame(frame)
                    await websocket.send(jpeg_bytes)
                    frame_count += 1
                    if self.config.max_frames and frame_count >= self.config.max_frames:
                        return
                    await asyncio.sleep(self.config.sample_interval_seconds)
        finally:
            capture.release()

    def _encode_frame(self, frame: np.ndarray) -> bytes:
        params = [int(cv2.IMWRITE_JPEG_QUALITY), int(self.config.jpeg_quality)]
        success, encoded = cv2.imencode(".jpg", frame, params)
        if not success:
            raise RuntimeError("Failed to encode frame to JPEG")
        return encoded.tobytes()

    def _frame_to_base64(self, frame: np.ndarray) -> str:
        return base64.b64encode(self._encode_frame(frame)).decode("ascii")

    async def _snapshot_loop(self, session_id: int) -> None:
        poll_count = 0
        while not self._stop_event.is_set():
            await asyncio.sleep(self.config.snapshot_poll_interval_seconds)
            poll_count += 1
            try:
                approvals = await self._fetch_snapshot_approvals(session_id)
                await self._process_snapshot_approvals(session_id, approvals)
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - defensive logging path
                logger.exception("Deskcam snapshot polling failed")
            if self.config.max_snapshot_polls and poll_count >= self.config.max_snapshot_polls:
                return

    async def _fetch_snapshot_approvals(self, session_id: int) -> list[dict[str, Any]]:
        async with self._client_ctx() as client:
            response = await client.get(
                f"/vision/device/session/{session_id}/snapshot/approvals",
                headers=self._headers(),
            )
            response.raise_for_status()
            return response.json()

    async def _process_snapshot_approvals(self, session_id: int, approvals: list[dict[str, Any]]) -> None:
        if not approvals or self._last_frame is None:
            return
        for approval in approvals:
            approval_id = approval.get("id")
            status_value = approval.get("status")
            if not approval_id or status_value != "approved" or approval_id in self._processed_approvals:
                continue
            await self._store_snapshot(session_id, int(approval_id))
            self._processed_approvals.add(int(approval_id))

    async def _store_snapshot(self, session_id: int, approval_id: int) -> None:
        frame = self._last_frame
        if frame is None:
            return
        payload = {
            "approval_id": approval_id,
            "image_base64": self._frame_to_base64(frame),
            "ts": datetime.utcnow().isoformat(),
        }
        async with self._client_ctx() as client:
            response = await client.post(
                f"/vision/session/{session_id}/snapshot",
                headers=self._headers(),
                json=payload,
            )
            response.raise_for_status()


config = DeskCamConfig.from_env()
service = DeskCamService(config)
app = FastAPI(title="Jarvis Desk Camera Service")


def _service_state() -> dict[str, Any]:
    return {
        "session_id": service.session_id,
        "running": service.is_running(),
        "last_frame_ts": service.last_frame_ts.isoformat() if service.last_frame_ts else None,
        "pointer": service.pointer_state(),
    }


@app.on_event("startup")
async def startup() -> None:
    if not config.auto_start:
        if not config.device_token:
            logger.warning("Deskcam device token missing; auto start disabled")
        return
    try:
        await asyncio.wait_for(service.start(), timeout=config.startup_timeout_seconds)
        logger.info("Deskcam session started", extra={"session_id": service.session_id})
    except Exception:  # pragma: no cover - startup logging path
        logger.exception("Deskcam failed to start automatically")


@app.on_event("shutdown")
async def shutdown() -> None:
    if service.is_running():
        await service.stop()


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict[str, Any]:
    return {"status": "ready", **_service_state()}


@app.post("/session/start")
async def start_session() -> dict[str, Any]:
    if not config.device_token:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Deskcam device token is not configured")
    try:
        session_id = await service.start()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(status_code=exc.response.status_code, detail=exc.response.text) from exc
    except Exception as exc:  # pragma: no cover - defensive path
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)) from exc
    return {"session_id": session_id, **_service_state()}


@app.post("/session/stop")
async def stop_session() -> dict[str, Any]:
    await service.stop()
    return _service_state()


@app.post("/snapshot/sync")
async def snapshot_sync() -> dict[str, Any]:
    session_id = service.session_id
    if not session_id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Deskcam session not running")
    approvals = await service._fetch_snapshot_approvals(session_id)
    await service._process_snapshot_approvals(session_id, approvals)
    return {"processed_approvals": sorted(service._processed_approvals), **_service_state()}


@app.get("/state")
def state() -> dict[str, Any]:
    return _service_state()


@app.get("/pointer/state")
def pointer_state() -> dict[str, Any]:
    return service.pointer_state()


@app.get("/pointer/calibration")
def get_pointer_calibration() -> dict[str, Any]:
    calibration = service.calibration()
    if calibration is None:
        return {"enabled": False, **Calibration().to_dict()}
    return {"enabled": True, **calibration.to_dict()}


@app.post("/pointer/calibration")
def update_pointer_calibration(payload: dict[str, float]) -> dict[str, Any]:
    if service.calibration() is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Pointer tracking disabled")
    calibration = Calibration(
        x_min=float(payload.get("x_min", 0.0)),
        y_min=float(payload.get("y_min", 0.0)),
        x_max=float(payload.get("x_max", 1.0)),
        y_max=float(payload.get("y_max", 1.0)),
    )
    updated = service.update_calibration(calibration)
    return {"enabled": True, **updated.to_dict()}

