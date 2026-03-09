from __future__ import annotations

import json
import os
import time
from datetime import datetime

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from starlette import status

API_URL = os.getenv("API_URL", "http://api:8000")
DEVICE_TOKEN = os.getenv("DEVICE_TOKEN")
SAMPLE_INTERVAL_SECONDS = float(os.getenv("VISION_SAMPLE_INTERVAL", "0.5"))

app = FastAPI(title="Jarvis Vision Service")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict:
    return {"status": "ready"}


def _mock_inference() -> dict:
    return {
        "ocr_text": "Desk note: tighten the small screw first.",
        "objects_json": [
            {"label": "screw", "confidence": 0.91},
            {"label": "bolt", "confidence": 0.72},
            {"label": "paper", "confidence": 0.66},
        ],
        "scene_summary": "A desk workspace with tools, a sheet of paper, and a loose screw.",
    }


def _mock_face_tracks() -> list[dict]:
    return [
        {
            "track_id": "face-1",
            "bbox_json": {"x": 0.42, "y": 0.18, "w": 0.2, "h": 0.2},
            "embedding_vector": [0.12, 0.4, 0.33, 0.27],
        }
    ]


async def _validate_device_token(device_token: str) -> bool:
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(
            f"{API_URL}/vision/device/session/active",
            headers={"X-Device-Token": device_token},
        )
    if response.status_code in {status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN}:
        return False
    if response.status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
        return False
    return True


@app.websocket("/ws/camera")
async def camera_stream(websocket: WebSocket):
    await websocket.accept()
    device_token = websocket.query_params.get("device_token")
    if not device_token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    if not await _validate_device_token(device_token):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    headers = {"X-Device-Token": device_token}
    last_sample = 0.0
    try:
        while True:
            message = await websocket.receive()
            payload: dict | None = None
            if "text" in message and message["text"]:
                payload = json.loads(message["text"])
            elif "bytes" in message and message["bytes"]:
                payload = {
                    "session_id": websocket.query_params.get("session_id"),
                    "timestamp": websocket.query_params.get("timestamp"),
                }
            if not payload:
                continue
            session_id = payload.get("session_id")
            if not session_id:
                await websocket.send_text("Missing session_id")
                continue
            now = time.time()
            if now - last_sample < SAMPLE_INTERVAL_SECONDS:
                continue
            last_sample = now
            inference = _mock_inference()
            observation = {
                "ts": payload.get("timestamp") or datetime.utcnow().isoformat(),
                "ocr_text": inference["ocr_text"],
                "objects_json": inference["objects_json"],
                "scene_summary": inference["scene_summary"],
            }
            async with httpx.AsyncClient() as client:
                await client.post(
                    f"{API_URL}/vision/session/{session_id}/observation",
                    json=observation,
                    headers=headers,
                    timeout=10.0,
                )
                await client.post(
                    f"{API_URL}/vision/session/{session_id}/faces",
                    json=[
                        {
                            **track,
                            "last_seen_ts": observation["ts"],
                        }
                        for track in _mock_face_tracks()
                    ],
                    headers=headers,
                    timeout=10.0,
                )
    except WebSocketDisconnect:
        return

