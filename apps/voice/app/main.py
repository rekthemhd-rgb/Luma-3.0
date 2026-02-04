from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

API_URL = os.getenv("API_URL", "http://api:8000")
VOICE_PROTOCOL_VERSION = 1

TTS_AUDIO_FORMAT_PCM = "pcm_s16le"

app = FastAPI(title="Atlas Voice Service")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict:
    return {"status": "ready"}


class VoiceState(str, Enum):
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    PROCESSING = "PROCESSING"
    SPEAKING = "SPEAKING"


@dataclass
class VoiceSession:
    session_id: int | None = None
    state: VoiceState = VoiceState.IDLE


@dataclass
class TTSResult:
    audio_bytes: bytes
    audio_format: str
    sample_rate_hz: int
    channels: int


class TTSProvider:
    def synthesize(self, text: str) -> TTSResult:
        raise NotImplementedError


class LocalSilenceTTS(TTSProvider):
    def __init__(self, *, sample_rate_hz: int = 24000, channels: int = 1) -> None:
        self.sample_rate_hz = sample_rate_hz
        self.channels = channels

    def synthesize(self, text: str) -> TTSResult:
        words = text.split()
        duration_s = max(0.4, 0.18 * max(len(words), 1))
        total_samples = int(duration_s * self.sample_rate_hz)
        sample_width = 2
        audio_bytes = b"\x00" * total_samples * self.channels * sample_width
        return TTSResult(
            audio_bytes=audio_bytes,
            audio_format=TTS_AUDIO_FORMAT_PCM,
            sample_rate_hz=self.sample_rate_hz,
            channels=self.channels,
        )


def _matches_wakeword(text: str) -> bool:
    return text.strip().lower() == "atlas"


def _chunk_tts(text: str, max_len: int = 80) -> list[str]:
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    for word in words:
        current.append(word)
        if len(" ".join(current)) >= max_len:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks or [text]


async def _emit_state(ws: WebSocket, state: VoiceState) -> None:
    await ws.send_json(
        {
            "v": VOICE_PROTOCOL_VERSION,
            "type": "STATUS",
            "state": state.value,
            "ts": datetime.utcnow().isoformat(),
        }
    )


async def _get_auth_headers(client: httpx.AsyncClient) -> dict[str, str]:
    token = os.getenv("VOICE_ACCESS_TOKEN")
    if token:
        return {"Authorization": f"Bearer {token}"}
    email = os.getenv("VOICE_AUTH_EMAIL")
    password = os.getenv("VOICE_AUTH_PASSWORD")
    if not email or not password:
        return {}
    response = await client.post(
        f"{API_URL}/auth/login",
        data={"username": email, "password": password},
    )
    response.raise_for_status()
    token = response.json().get("access_token")
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _augment_headers(headers: dict[str, str]) -> dict[str, str]:
    device_token = os.getenv("VOICE_DEVICE_TOKEN")
    if not device_token:
        return headers
    return {**headers, "X-Device-Token": device_token}


async def _create_voice_session(client: httpx.AsyncClient, headers: dict[str, str]) -> int:
    payload = {"type": "voice", "started_at": datetime.utcnow().isoformat()}
    response = await client.post(f"{API_URL}/sessions", json=payload, headers=headers)
    response.raise_for_status()
    data = response.json()
    return data["id"]


async def _run_assistant_command(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    session_id: int,
    text: str,
    push_to_talk: bool = False,
) -> dict[str, Any]:
    payload = {
        "session_id": session_id,
        "text": text,
        "channel": "voice",
        "push_to_talk": push_to_talk,
    }
    response = await client.post(f"{API_URL}/assistant/command", json=payload, headers=headers)
    response.raise_for_status()
    return response.json()


async def _send_wake_event(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    session_id: int,
) -> None:
    payload = {"session_id": session_id}
    response = await client.post(f"{API_URL}/assistant/wake", json=payload, headers=headers)
    response.raise_for_status()


async def _send_cancel_event(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    session_id: int | None,
) -> None:
    if session_id is None:
        return
    payload = {"session_id": session_id}
    response = await client.post(f"{API_URL}/assistant/cancel", json=payload, headers=headers)
    response.raise_for_status()


def _get_tts_provider() -> TTSProvider:
    provider = os.getenv("VOICE_TTS_PROVIDER", "local").lower()
    sample_rate = int(os.getenv("VOICE_TTS_SAMPLE_RATE", "24000"))
    channels = int(os.getenv("VOICE_TTS_CHANNELS", "1"))
    if provider == "local":
        return LocalSilenceTTS(sample_rate_hz=sample_rate, channels=channels)
    return LocalSilenceTTS(sample_rate_hz=sample_rate, channels=channels)


async def _stream_tts_audio(ws: WebSocket, text: str, provider: TTSProvider) -> None:
    result = provider.synthesize(text)
    audio_bytes = result.audio_bytes or b""
    chunk_size = int(result.sample_rate_hz * result.channels * 2 * 0.02)
    if chunk_size <= 0:
        chunk_size = 640
    if not audio_bytes:
        await ws.send_json(
            {
                "v": VOICE_PROTOCOL_VERSION,
                "type": "TTS_AUDIO_FRAME",
                "audio_format": result.audio_format,
                "sample_rate_hz": result.sample_rate_hz,
                "channels": result.channels,
                "data_base64": "",
                "is_final": True,
            }
        )
        return
    chunks = [audio_bytes[i : i + chunk_size] for i in range(0, len(audio_bytes), chunk_size)]
    for index, chunk in enumerate(chunks):
        await ws.send_json(
            {
                "v": VOICE_PROTOCOL_VERSION,
                "type": "TTS_AUDIO_FRAME",
                "audio_format": result.audio_format,
                "sample_rate_hz": result.sample_rate_hz,
                "channels": result.channels,
                "data_base64": base64.b64encode(chunk).decode("ascii"),
                "is_final": index == len(chunks) - 1,
            }
        )


@app.websocket("/ws/voice")
async def voice_ws(ws: WebSocket) -> None:
    await ws.accept()
    session = VoiceSession()
    tts_provider = _get_tts_provider()
    text_only_fallback = os.getenv("VOICE_TEXT_ONLY_FALLBACK", "false").lower() == "true"
    await _emit_state(ws, session.state)
    async with httpx.AsyncClient(timeout=30.0) as client:
        headers = _augment_headers(await _get_auth_headers(client))
        if not headers:
            await ws.send_json(
                {
                    "v": VOICE_PROTOCOL_VERSION,
                    "type": "STATUS",
                    "state": session.state.value,
                    "error": "Missing voice authentication",
                }
            )
            await ws.close(code=1008)
            return
        try:
            while True:
                message = await ws.receive_text()
                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    await ws.send_json(
                        {
                            "v": VOICE_PROTOCOL_VERSION,
                            "type": "STATUS",
                            "state": session.state.value,
                            "error": "Invalid JSON",
                        }
                    )
                    continue

                event_type = payload.get("type")
                text = payload.get("text", "")
                version = payload.get("v", VOICE_PROTOCOL_VERSION)
                if version != VOICE_PROTOCOL_VERSION:
                    await ws.send_json(
                        {
                            "v": VOICE_PROTOCOL_VERSION,
                            "type": "STATUS",
                            "state": session.state.value,
                            "error": "Unsupported protocol version",
                        }
                    )
                    continue

                if event_type in {"wakeword", "WAKE"}:
                    if not _matches_wakeword(text):
                        if event_type == "wakeword":
                            continue
                    session.session_id = await _create_voice_session(client, headers)
                    session.state = VoiceState.LISTENING
                    await ws.send_json(
                        {
                            "v": VOICE_PROTOCOL_VERSION,
                            "type": "STATUS",
                            "state": session.state.value,
                            "session_id": session.session_id,
                        }
                    )
                    await _send_wake_event(client, headers, session.session_id)
                    continue

                if event_type in {"partial_transcript", "transcript", "COMMAND"}:
                    if session.state != VoiceState.LISTENING:
                        continue
                    is_final = payload.get("is_final", event_type in {"transcript", "COMMAND"})
                    await ws.send_json(
                        {
                            "v": VOICE_PROTOCOL_VERSION,
                            "type": "STATUS",
                            "state": session.state.value,
                            "partial_transcript": text,
                        }
                    )
                    if event_type == "partial_transcript" or not is_final:
                        continue

                    session.state = VoiceState.PROCESSING
                    await _emit_state(ws, session.state)

                    if session.session_id is None:
                        await ws.send_json(
                            {
                                "v": VOICE_PROTOCOL_VERSION,
                                "type": "STATUS",
                                "state": session.state.value,
                                "error": "No active session",
                            }
                        )
                        session.state = VoiceState.IDLE
                        await _emit_state(ws, session.state)
                        continue

                    response = await _run_assistant_command(
                        client,
                        headers,
                        session.session_id,
                        text,
                        push_to_talk=payload.get("push_to_talk", False),
                    )
                    response_text = response.get("text", "")
                    await ws.send_json(
                        {
                            "v": VOICE_PROTOCOL_VERSION,
                            "type": "STATUS",
                            "state": session.state.value,
                            "assistant_text": response_text,
                            "cards": response.get("cards"),
                        }
                    )

                    session.state = VoiceState.SPEAKING
                    await _emit_state(ws, session.state)
                    if text_only_fallback:
                        for chunk in _chunk_tts(response_text):
                            await ws.send_json(
                                {
                                    "v": VOICE_PROTOCOL_VERSION,
                                    "type": "STATUS",
                                    "state": session.state.value,
                                    "tts_text_chunk": chunk,
                                }
                            )
                        await ws.send_json(
                            {
                                "v": VOICE_PROTOCOL_VERSION,
                                "type": "STATUS",
                                "state": session.state.value,
                                "tts_done": True,
                            }
                        )
                    else:
                        await _stream_tts_audio(ws, response_text, tts_provider)
                    session.state = VoiceState.IDLE
                    await _emit_state(ws, session.state)
                    continue

                if event_type == "CANCEL":
                    await _send_cancel_event(client, headers, session.session_id)
                    session.state = VoiceState.IDLE
                    await _emit_state(ws, session.state)
        except WebSocketDisconnect:
            return
