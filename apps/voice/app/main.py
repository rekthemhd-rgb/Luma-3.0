from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import subprocess
import time
import wave
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from .conversation import (
    AdaptiveSilenceTracker,
    ConversationConfig,
    VoiceEvent,
    VoiceState,
    apply_transition,
    detect_language,
    estimate_wait_timeout_ms,
    contains_stop_phrase,
    is_stop_phrase,
    split_sentences,
    stop_phrase_response,
)

API_URL = os.getenv("API_URL", "http://api:8000")
VOICE_PROTOCOL_VERSION = 1
ASSISTANT_TIMEOUT_S = float(os.getenv("VOICE_ASSISTANT_TIMEOUT_S", "45"))
STT_TIMEOUT_S = max(3.0, float(os.getenv("VOICE_STT_TIMEOUT_S", "8")))
STT_MIN_AUDIO_MS = max(250, int(os.getenv("VOICE_STT_MIN_AUDIO_MS", "500")))
MISSION_FOLLOWUP_GRACE_S = max(15.0, float(os.getenv("VOICE_MISSION_FOLLOWUP_GRACE_S", "120")))
BARGE_IN_MIN_SPEECH_MS = max(120, int(os.getenv("VOICE_BARGE_IN_MIN_SPEECH_MS", "280")))
BARGE_IN_ENERGY_THRESHOLD = max(120.0, float(os.getenv("VOICE_BARGE_IN_ENERGY_THRESHOLD", "260")))
BARGE_IN_MAX_BUFFER_MS = max(1000, int(os.getenv("VOICE_BARGE_IN_MAX_BUFFER_MS", "6000")))
VOICE_ECHO_GUARD_S = max(0.0, float(os.getenv("VOICE_ECHO_GUARD_S", "2.8")))

TTS_AUDIO_FORMAT_PCM = "pcm_s16le"

app = FastAPI(title="Jarvis Voice Service")


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict:
    return {"status": "ready"}


@dataclass
class VoiceSession:
    session_id: int | None = None
    state: VoiceState = VoiceState.IDLE
    device_token: str | None = None
    client_session_id: str | None = None
    language: str | None = None
    last_user_text: str | None = None
    last_assistant_text: str | None = None
    last_state_ts: float = field(default_factory=time.time)
    listening_started_ts: float | None = None
    last_audio_ts: float | None = None
    last_speech_ts: float | None = None
    has_speech: bool = False
    prompt_sent: bool = False
    wait_deadline_ts: float | None = None
    wake_deadline_ts: float | None = None
    barge_in_requested: bool = False
    barge_in_buffer: bytearray = field(default_factory=bytearray)
    client_tts_playing: bool = False
    audio_buffer: bytearray = field(default_factory=bytearray)
    sample_rate_hz: int = 16000
    channels: int = 1
    frame_ms: int = 20
    tracker: AdaptiveSilenceTracker = field(default_factory=AdaptiveSilenceTracker)
    last_partial_ts: float = 0.0
    partial_inflight: bool = False
    mission_status: str | None = None
    mission_followup_deadline_ts: float | None = None
    speaking_interrupt_ms: int = 0
    echo_guard_until_ts: float = 0.0
    ducking_active: bool = False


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
        duration_s = max(0.35, 0.16 * max(len(words), 1))
        total_samples = int(duration_s * self.sample_rate_hz)
        sample_width = 2
        audio_bytes = b"\x00" * total_samples * self.channels * sample_width
        return TTSResult(
            audio_bytes=audio_bytes,
            audio_format=TTS_AUDIO_FORMAT_PCM,
            sample_rate_hz=self.sample_rate_hz,
            channels=self.channels,
        )


class EspeakTTS(TTSProvider):
    def __init__(self, *, language: str | None = None) -> None:
        self.language = language

    def synthesize(self, text: str) -> TTSResult:
        voice = "de" if (self.language or "de").startswith("de") else "en"
        try:
            result = subprocess.run(
                ["espeak-ng", "--stdout", "-v", voice, "-b", "16", text],
                check=True,
                capture_output=True,
            )
        except Exception:
            # Fallback to silence if espeak fails.
            return LocalSilenceTTS().synthesize(text)
        wav_bytes = result.stdout
        buffer = io.BytesIO(wav_bytes)
        with wave.open(buffer, "rb") as wf:
            channels = wf.getnchannels()
            sample_rate = wf.getframerate()
            audio_bytes = wf.readframes(wf.getnframes())
        return TTSResult(
            audio_bytes=audio_bytes,
            audio_format=TTS_AUDIO_FORMAT_PCM,
            sample_rate_hz=sample_rate,
            channels=channels,
        )

class PiperTTS(TTSProvider):
    def __init__(
        self,
        *,
        model_path: str,
        config_path: str | None = None,
        binary: str = "piper",
        speaker: str | None = None,
        length_scale: str | None = None,
        noise_scale: str | None = None,
        noise_w: str | None = None,
    ) -> None:
        self.model_path = model_path
        self.config_path = config_path
        self.binary = binary
        self.speaker = speaker
        self.length_scale = length_scale
        self.noise_scale = noise_scale
        self.noise_w = noise_w

    def _read_config(self) -> tuple[int, int]:
        if not self.config_path:
            return 22050, 1
        try:
            with open(self.config_path, "r", encoding="utf-8") as fh:
                cfg = json.load(fh)
            audio_cfg = cfg.get("audio", {})
            sample_rate = int(audio_cfg.get("sample_rate", 22050))
            channels = int(audio_cfg.get("channels", 1))
            return sample_rate, channels
        except Exception:
            return 22050, 1

    def synthesize(self, text: str) -> TTSResult:
        if not self.model_path or not os.path.exists(self.model_path):
            return LocalSilenceTTS().synthesize(text)
        output_file = None
        try:
            output_file = "piper_out.wav"
            cmd = [self.binary, "--model", self.model_path, "--output_file", output_file]
            if self.config_path and os.path.exists(self.config_path):
                cmd += ["--config", self.config_path]
            if self.speaker:
                cmd += ["--speaker", str(self.speaker)]
            if self.length_scale:
                cmd += ["--length_scale", str(self.length_scale)]
            if self.noise_scale:
                cmd += ["--noise_scale", str(self.noise_scale)]
            if self.noise_w:
                cmd += ["--noise_w", str(self.noise_w)]
            subprocess.run(
                cmd,
                input=text.encode("utf-8"),
                check=True,
                capture_output=True,
            )
            with wave.open(output_file, "rb") as wf:
                channels = wf.getnchannels()
                sample_rate = wf.getframerate()
                audio_bytes = wf.readframes(wf.getnframes())
            if not audio_bytes:
                return LocalSilenceTTS().synthesize(text)
            return TTSResult(
                audio_bytes=audio_bytes,
                audio_format=TTS_AUDIO_FORMAT_PCM,
                sample_rate_hz=sample_rate,
                channels=channels,
            )
        except Exception:
            sample_rate, channels = self._read_config()
            return LocalSilenceTTS(sample_rate_hz=sample_rate, channels=channels).synthesize(text)
        finally:
            if output_file:
                try:
                    os.remove(output_file)
                except Exception:
                    pass

class OpenAITTS(TTSProvider):
    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gpt-4o-mini-tts",
        voice: str = "marin",
        sample_rate_hz: int = 24000,
        channels: int = 1,
        speed: float = 1.0,
        instructions: str | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.voice = voice
        self.sample_rate_hz = sample_rate_hz
        self.channels = channels
        self.speed = speed
        self.instructions = instructions

    def synthesize(self, text: str) -> TTSResult:
        if not self.api_key:
            return LocalSilenceTTS().synthesize(text)
        payload: dict[str, Any] = {
            "model": self.model,
            "input": text,
            "voice": self.voice,
            "response_format": "pcm",
            "speed": self.speed,
        }
        if self.instructions and self.model not in {"tts-1", "tts-1-hd"}:
            payload["instructions"] = self.instructions
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        try:
            response = httpx.post(
                "https://api.openai.com/v1/audio/speech",
                headers=headers,
                json=payload,
                timeout=30.0,
            )
            response.raise_for_status()
            audio_bytes = response.content
            if not audio_bytes:
                return LocalSilenceTTS().synthesize(text)
            return TTSResult(
                audio_bytes=audio_bytes,
                audio_format=TTS_AUDIO_FORMAT_PCM,
                sample_rate_hz=self.sample_rate_hz,
                channels=self.channels,
            )
        except Exception:
            return LocalSilenceTTS().synthesize(text)


def _matches_wakeword(text: str) -> bool:
    return text.strip().lower() == "jarvis"


def _normalize_text(text: str) -> str:
    cleaned = text.strip().lower()
    cleaned = cleaned.replace("’", "'").replace("`", "'")
    for ch in [".", ",", "!", "?", ";", ":", "\"", "(", ")", "[", "]"]:
        cleaned = cleaned.replace(ch, " ")
    cleaned = " ".join(cleaned.split())
    return cleaned


def _is_phantom_transcript(text: str) -> bool:
    normalized = _normalize_text(text)
    if not normalized:
        return False
    if "untertitel im auftrag des zdf" in normalized:
        return True
    if "untertitel im auftrag des zdf fuer funk" in normalized:
        return True
    if "thank you for watching" in normalized:
        return True
    if "subscribe" in normalized or "like and subscribe" in normalized:
        return True
    if "the power is off" in normalized or "the power is not working" in normalized:
        return True
    if "lets try it" in normalized or "let's try it" in normalized:
        return True
    if normalized in {"the end", "you"}:
        return True
    return False


def _is_echo_transcript(text: str, last_assistant: str | None) -> bool:
    if not last_assistant:
        return False
    norm_text = _normalize_text(text)
    norm_assistant = _normalize_text(last_assistant)
    if not norm_text or not norm_assistant:
        return False
    if norm_text == norm_assistant:
        return True
    if norm_text in norm_assistant or norm_assistant in norm_text:
        return True
    words_text = set(norm_text.split())
    words_assistant = set(norm_assistant.split())
    if not words_text or not words_assistant:
        return False
    overlap = len(words_text & words_assistant) / float(len(words_text))
    if overlap >= 0.8:
        return True
    union = len(words_text | words_assistant)
    jaccard = (len(words_text & words_assistant) / float(union)) if union else 0.0
    if jaccard >= 0.62:
        return True
    if len(norm_text) <= 14 and norm_text in norm_assistant:
        return True
    return False

def _is_gibberish_transcript(text: str, language: str | None) -> bool:
    normalized = _normalize_text(text)
    if not normalized:
        return False
    if len(normalized) < 3:
        return True
    letters = sum(ch.isalpha() for ch in normalized)
    if letters / max(len(normalized), 1) < 0.5:
        return True
    lang = (language or "de").split("-", 1)[0].lower()
    if lang in {"de", "en"}:
        non_latin = sum(1 for ch in text if ch.isalpha() and not ("a" <= ch.lower() <= "z" or ch in "äöüß"))
        if non_latin / max(letters, 1) > 0.4:
            return True
    return False


async def _emit_state(ws: WebSocket, session: VoiceSession, *, error: str | None = None) -> None:
    payload: dict[str, Any] = {
        "v": VOICE_PROTOCOL_VERSION,
        "type": "STATE_UPDATE",
        "state": session.state.value,
        "ts": datetime.utcnow().isoformat(),
    }
    if session.session_id is not None:
        payload["session_id"] = session.session_id
    if session.client_session_id:
        payload["client_session_id"] = session.client_session_id
    if session.last_assistant_text:
        payload["assistant_text"] = session.last_assistant_text
    if session.language:
        payload["language"] = session.language
    if error:
        payload["error"] = error
    await ws.send_json(payload)


async def _emit_transcript(ws: WebSocket, text: str, final: bool, language: str | None = None) -> None:
    await ws.send_json(
        {
            "v": VOICE_PROTOCOL_VERSION,
            "type": "FINAL_TRANSCRIPT" if final else "PARTIAL_TRANSCRIPT",
            "text": text,
            "language": language,
            "ts": datetime.utcnow().isoformat(),
        }
    )


async def _emit_assistant_text(ws: WebSocket, text: str, language: str | None = None) -> None:
    await ws.send_json(
        {
            "v": VOICE_PROTOCOL_VERSION,
            "type": "ASSISTANT_TEXT",
            "text": text,
            "language": language,
            "ts": datetime.utcnow().isoformat(),
        }
    )


async def _set_audio_policy_ducking(ws: WebSocket, session: VoiceSession, enabled: bool) -> None:
    if session.ducking_active == enabled:
        return
    session.ducking_active = enabled
    await ws.send_json(
        {
            "v": VOICE_PROTOCOL_VERSION,
            "type": "AUDIO_POLICY",
            "policy": "duck" if enabled else "normal",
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
    try:
        response = await client.post(
            f"{API_URL}/auth/login",
            data={"username": email, "password": password},
        )
        response.raise_for_status()
        token = response.json().get("access_token")
        if not token:
            return {}
        return {"Authorization": f"Bearer {token}"}
    except Exception:
        # Auth bootstrap can fail in local/dev environments. Device-token auth still works.
        return {}


def _augment_headers(headers: dict[str, str], device_token: str | None) -> dict[str, str]:
    device_token = device_token or os.getenv("VOICE_DEVICE_TOKEN")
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
    session_id: int | None,
    text: str,
    language: str | None,
) -> dict[str, Any]:
    payload = {
        "text": text,
        "channel": "voice",
        "push_to_talk": False,
        "language": language,
        "response_language": language,
        "sync": True,
    }
    if session_id is not None:
        payload["session_id"] = session_id
    endpoint = "/assistant-device/command" if "X-Device-Token" in headers else "/assistant/command"
    response = await asyncio.wait_for(
        client.post(f"{API_URL}{endpoint}", json=payload, headers=headers),
        timeout=ASSISTANT_TIMEOUT_S,
    )
    response.raise_for_status()
    return response.json()


def _extract_response_text(response: dict[str, Any]) -> str:
    text = (response.get("text") or "").strip()
    if text:
        prefix = _mission_voice_prefix_from_response(response)
        return _merge_operator_prefix(prefix, text)
    report_md = (response.get("report_md") or "").strip()
    if report_md:
        lines = [line.strip() for line in report_md.splitlines()]
        if "# Summary" in lines:
            start = lines.index("# Summary") + 1
            summary_block: list[str] = []
            for line in lines[start:]:
                if not line:
                    continue
                if line.startswith("#"):
                    break
                summary_block.append(line.lstrip("- ").strip())
            if summary_block:
                first = summary_block[0]
                if len(summary_block) > 1:
                    question_item = next((item for item in summary_block[1:] if "?" in item), None)
                    if first.endswith(":"):
                        top_items = [item for item in summary_block[1:4] if item]
                        if question_item and question_item not in top_items:
                            top_items.append(question_item)
                        if top_items:
                            prefix = _mission_voice_prefix_from_response(response)
                            return _merge_operator_prefix(prefix, f"{first} {', '.join(top_items)}")
                    elif question_item:
                        prefix = _mission_voice_prefix_from_response(response)
                        return _merge_operator_prefix(prefix, f"{first} {question_item}")
                prefix = _mission_voice_prefix_from_response(response)
                return _merge_operator_prefix(prefix, first)
        for line in lines:
            if line and not line.startswith("#"):
                prefix = _mission_voice_prefix_from_response(response)
                return _merge_operator_prefix(prefix, line.lstrip("- ").strip())
    fallback = (response.get("description") or "").strip()
    return _merge_operator_prefix(_mission_voice_prefix_from_response(response), fallback)


def _mission_voice_prefix_from_response(response: dict[str, Any]) -> str:
    goal_payload = response.get("goal_payload") if isinstance(response.get("goal_payload"), dict) else {}
    mission = goal_payload.get("mission") if isinstance(goal_payload.get("mission"), dict) else {}
    status = str(mission.get("status") or "").strip().lower()
    if status == "needs_input":
        return "Ich brauche noch Details."
    if status == "awaiting_approval":
        return "Ich warte auf deine Freigabe."
    if status == "blocked":
        return "Ich bin blockiert."
    return ""


def _mission_status_from_response(response: dict[str, Any]) -> str:
    goal_payload = response.get("goal_payload") if isinstance(response.get("goal_payload"), dict) else {}
    mission = goal_payload.get("mission") if isinstance(goal_payload.get("mission"), dict) else {}
    return str(mission.get("status") or "").strip().lower()


def _is_open_mission_status(status: str | None) -> bool:
    return str(status or "").strip().lower() in {"needs_input", "awaiting_approval", "blocked"}


def _update_mission_followup_window(session: VoiceSession, response: dict[str, Any]) -> None:
    status = _mission_status_from_response(response)
    session.mission_status = status or None
    if _is_open_mission_status(status):
        session.mission_followup_deadline_ts = time.time() + MISSION_FOLLOWUP_GRACE_S
        return
    session.mission_followup_deadline_ts = None


def _can_auto_resume_without_wake(session: VoiceSession, text: str) -> bool:
    if session.state != VoiceState.IDLE:
        return False
    if not text.strip():
        return False
    if is_stop_phrase(text):
        return False
    if not _is_open_mission_status(session.mission_status):
        return False
    deadline = session.mission_followup_deadline_ts
    if deadline is None:
        return False
    return time.time() <= deadline


def _merge_operator_prefix(prefix: str, text: str) -> str:
    prefix_clean = str(prefix or "").strip()
    text_clean = str(text or "").strip()
    if not prefix_clean:
        return text_clean
    if not text_clean:
        return prefix_clean
    if text_clean.lower().startswith(prefix_clean.lower()):
        return text_clean
    return f"{prefix_clean} {text_clean}"


def _assistant_error_response(language: str | None) -> str:
    lang = (language or "de").split("-", 1)[0].lower()
    return (
        "Entschuldige, das dauert gerade zu lange."
        if lang == "de"
        else "Sorry, that's taking too long."
    )


async def _send_wake_event(client: httpx.AsyncClient, headers: dict[str, str], session_id: int) -> None:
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


async def _run_stt(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    pcm_bytes: bytes,
    sample_rate_hz: int,
    channels: int,
    language: str | None,
) -> str | None:
    if "X-Device-Token" not in headers:
        return None
    wav_bytes = _pcm_to_wav(pcm_bytes, sample_rate_hz, channels)
    files = {"audio": ("audio.wav", wav_bytes, "audio/wav")}
    data = {}
    if language:
        data["language"] = language
    try:
        response = await asyncio.wait_for(
            client.post(f"{API_URL}/assistant/stt", files=files, data=data, headers=headers),
            timeout=STT_TIMEOUT_S,
        )
        response.raise_for_status()
        payload = response.json()
        return payload.get("text")
    except Exception:
        return None


def _get_tts_provider(language: str | None = None) -> TTSProvider:
    provider = os.getenv("VOICE_TTS_PROVIDER", "local").lower()
    sample_rate = int(os.getenv("VOICE_TTS_SAMPLE_RATE", "24000"))
    channels = int(os.getenv("VOICE_TTS_CHANNELS", "1"))
    if provider == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "")
        model = os.getenv("OPENAI_TTS_MODEL", "gpt-4o-mini-tts")
        voice = os.getenv("OPENAI_TTS_VOICE", "marin")
        speed = float(os.getenv("OPENAI_TTS_SPEED", "1.0"))
        instructions = os.getenv("OPENAI_TTS_INSTRUCTIONS")
        return OpenAITTS(
            api_key=api_key,
            model=model,
            voice=voice,
            sample_rate_hz=sample_rate,
            channels=channels,
            speed=speed,
            instructions=instructions,
        )
    if provider == "piper":
        model_path = os.getenv("PIPER_MODEL_PATH", "")
        config_path = os.getenv("PIPER_CONFIG_PATH") or None
        binary = os.getenv("PIPER_BINARY", "piper")
        speaker = os.getenv("PIPER_SPEAKER") or None
        length_scale = os.getenv("PIPER_LENGTH_SCALE") or None
        noise_scale = os.getenv("PIPER_NOISE_SCALE") or None
        noise_w = os.getenv("PIPER_NOISE_W") or None
        return PiperTTS(
            model_path=model_path,
            config_path=config_path,
            binary=binary,
            speaker=speaker,
            length_scale=length_scale,
            noise_scale=noise_scale,
            noise_w=noise_w,
        )
    if provider == "espeak":
        return EspeakTTS(language=language)
    if provider == "local":
        return LocalSilenceTTS(sample_rate_hz=sample_rate, channels=channels)
    return LocalSilenceTTS(sample_rate_hz=sample_rate, channels=channels)


def _pcm_to_wav(pcm_data: bytes, sample_rate: int, channels: int) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_data)
    return buffer.getvalue()


def _pcm_energy(pcm_data: bytes) -> float:
    if not pcm_data:
        return 0.0
    total = 0
    count = 0
    for i in range(0, len(pcm_data) - 1, 2):
        sample = int.from_bytes(pcm_data[i : i + 2], "little", signed=True)
        total += abs(sample)
        count += 1
    if count == 0:
        return 0.0
    return total / float(count)


def _chunk_audio(audio_bytes: bytes, sample_rate_hz: int, channels: int) -> list[bytes]:
    chunk_size = int(sample_rate_hz * channels * 2 * 0.02)
    if chunk_size <= 0:
        chunk_size = 640
    return [audio_bytes[i : i + chunk_size] for i in range(0, len(audio_bytes), chunk_size)]


def _pcm_duration_ms(pcm_data: bytes, sample_rate_hz: int, channels: int) -> int:
    denom = max(sample_rate_hz * max(channels, 1) * 2, 1)
    return int((len(pcm_data) / float(denom)) * 1000.0)


def _trim_barge_in_buffer(session: VoiceSession) -> None:
    max_bytes = int(session.sample_rate_hz * max(session.channels, 1) * 2 * (BARGE_IN_MAX_BUFFER_MS / 1000.0))
    if max_bytes <= 0:
        return
    overflow = len(session.barge_in_buffer) - max_bytes
    if overflow > 0:
        del session.barge_in_buffer[:overflow]


def _register_barge_in_audio(session: VoiceSession, pcm_bytes: bytes, frame_ms: int) -> None:
    if not pcm_bytes:
        return
    energy = _pcm_energy(pcm_bytes)
    if energy >= BARGE_IN_ENERGY_THRESHOLD:
        session.speaking_interrupt_ms += max(frame_ms, 10)
        session.barge_in_buffer.extend(pcm_bytes)
        _trim_barge_in_buffer(session)
    else:
        session.speaking_interrupt_ms = max(0, session.speaking_interrupt_ms - max(frame_ms, 10) * 2)
    if session.speaking_interrupt_ms >= BARGE_IN_MIN_SPEECH_MS:
        session.barge_in_requested = True


async def _stream_tts_audio(ws: WebSocket, text: str, provider: TTSProvider, session: VoiceSession) -> bool:
    sentences = split_sentences(text)
    for sentence in sentences:
        result = provider.synthesize(sentence)
        if not result.audio_bytes:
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
            continue
        chunks = _chunk_audio(result.audio_bytes, result.sample_rate_hz, result.channels)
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
        if session.barge_in_requested:
            return True
    return False


async def _maybe_emit_partial(
    ws: WebSocket,
    session: VoiceSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    config: ConversationConfig,
) -> None:
    if session.partial_inflight:
        return
    now = time.time()
    if now - session.last_partial_ts < 1.5:
        return
    if len(session.audio_buffer) < session.sample_rate_hz * 2 * 1.0:
        return
    if not session.has_speech or session.tracker.speech_ms() < config.min_speech_ms:
        return
    session.partial_inflight = True
    session.last_partial_ts = now
    chunk_size = int(session.sample_rate_hz * session.channels * 2 * 2.5)
    chunk = bytes(session.audio_buffer[-chunk_size:])
    energy = _pcm_energy(chunk)
    if energy < 180.0:
        session.partial_inflight = False
        return

    async def _run():
        try:
            text = await _run_stt(
                client,
                headers,
                chunk,
                session.sample_rate_hz,
                session.channels,
                session.language,
            )
            if text and session.state == VoiceState.LISTENING_USER:
                if _is_phantom_transcript(text) or _is_gibberish_transcript(text, session.language):
                    return
                await _emit_transcript(ws, text, final=False, language=session.language)
        finally:
            session.partial_inflight = False

    asyncio.create_task(_run())


def _apply_state(session: VoiceSession, event: VoiceEvent) -> None:
    new_state = apply_transition(session.state, event)
    if new_state != session.state:
        session.state = new_state
        session.last_state_ts = time.time()


async def _start_waiting(session: VoiceSession, ws: WebSocket, config: ConversationConfig) -> None:
    session.prompt_sent = False
    wait_ms = estimate_wait_timeout_ms(session.last_assistant_text, config)
    session.wait_deadline_ts = time.time() + wait_ms / 1000.0
    _apply_state(session, VoiceEvent.TTS_DONE)
    await _emit_state(ws, session)


async def _handle_timeout(
    ws: WebSocket,
    session: VoiceSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    config: ConversationConfig,
    tts_provider: TTSProvider,
) -> None:
    now = time.time()
    if session.state == VoiceState.WAKE_ARMED:
        if session.wake_deadline_ts and now >= session.wake_deadline_ts:
            _apply_state(session, VoiceEvent.TIMEOUT)
            await _emit_state(ws, session)
            return
    if session.state == VoiceState.LISTENING_USER:
        if session.has_speech and session.last_audio_ts and session.last_speech_ts:
            silence_ms = (now - session.last_speech_ts) * 1000.0
            threshold = session.tracker.dynamic_silence_ms(config)
            if silence_ms >= threshold and session.listening_started_ts:
                elapsed_ms = (now - session.listening_started_ts) * 1000.0
                if elapsed_ms < config.min_listen_ms:
                    return
                if session.tracker.speech_ms() < config.min_speech_ms:
                    return
                await _finalize_utterance(ws, session, client, headers, config, tts_provider)
                return
        if not session.has_speech and session.listening_started_ts:
            elapsed_ms = (now - session.listening_started_ts) * 1000.0
            if elapsed_ms >= 3_500:
                _apply_state(session, VoiceEvent.TIMEOUT)
                await _emit_state(ws, session)
                session.last_assistant_text = (
                    "Ich habe dich nicht verstanden."
                    if (session.language or "de").startswith("de")
                    else "I didn't catch that."
                )
                await _emit_assistant_text(ws, session.last_assistant_text, session.language)
                await _stream_tts_audio(ws, session.last_assistant_text, tts_provider, session)
                session.state = VoiceState.WAITING_USER
                await _emit_state(ws, session)
                session.wait_deadline_ts = time.time() + config.followup_prompt_ms / 1000.0
                return
        if not session.has_speech and session.listening_started_ts:
            elapsed_ms = (now - session.listening_started_ts) * 1000.0
            if elapsed_ms >= config.max_listen_ms:
                _apply_state(session, VoiceEvent.TIMEOUT)
                await _emit_state(ws, session)
                session.state = VoiceState.ENDING
                await _emit_state(ws, session)
                return
    if session.state == VoiceState.WAITING_USER:
        if session.wait_deadline_ts and now >= session.wait_deadline_ts:
            if not session.prompt_sent:
                prompt = "Mh?" if (session.language or "de").startswith("de") else "Yeah?"
                session.last_assistant_text = prompt
                await _emit_assistant_text(ws, prompt, session.language)
                session.state = VoiceState.SPEAKING
                await _emit_state(ws, session)
                await _stream_tts_audio(ws, prompt, tts_provider, session)
                session.prompt_sent = True
                session.wait_deadline_ts = time.time() + config.followup_prompt_ms / 1000.0
                session.state = VoiceState.WAITING_USER
                await _emit_state(ws, session)
            else:
                _apply_state(session, VoiceEvent.TIMEOUT)
                await _emit_state(ws, session)


async def _finalize_utterance(
    ws: WebSocket,
    session: VoiceSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    config: ConversationConfig,
    tts_provider: TTSProvider,
) -> None:
    if session.state != VoiceState.LISTENING_USER:
        return
    _apply_state(session, VoiceEvent.UTTERANCE_END)
    await _emit_state(ws, session)
    pcm_bytes = bytes(session.audio_buffer)
    session.audio_buffer.clear()
    session.has_speech = False
    session.last_audio_ts = None
    session.last_speech_ts = None
    transcript = ""
    avg_energy = _pcm_energy(pcm_bytes) if pcm_bytes else 0.0
    audio_ms = _pcm_duration_ms(pcm_bytes, session.sample_rate_hz, session.channels) if pcm_bytes else 0
    speech_ms = session.tracker.speech_ms()
    should_try_stt = False
    if pcm_bytes and audio_ms >= STT_MIN_AUDIO_MS:
        # Be permissive for mobile WS streaming: speech/activity trackers can under-detect.
        # If we captured enough audio, attempt STT and let backend decide.
        if speech_ms >= config.min_speech_ms or avg_energy >= 120.0 or audio_ms >= max(STT_MIN_AUDIO_MS, 1400):
            should_try_stt = True
    if should_try_stt:
        transcript = await _run_stt(
            client,
            headers,
            pcm_bytes,
            session.sample_rate_hz,
            session.channels,
            session.language,
        ) or ""
    session.last_user_text = transcript
    session.language = detect_language(transcript, session.language)
    tts_provider = _get_tts_provider(session.language)
    await _emit_transcript(ws, transcript, final=True, language=session.language)
    if _is_phantom_transcript(transcript) or _is_echo_transcript(transcript, session.last_assistant_text):
        transcript = ""
    if transcript and _is_gibberish_transcript(transcript, session.language):
        transcript = ""
    if pcm_bytes:
        if avg_energy < 120.0 and audio_ms < 1400:
            transcript = ""
        elif avg_energy < 220.0 and speech_ms < 300 and audio_ms < 1800:
            transcript = ""
    if not transcript.strip():
        transcript = ""
    if transcript and time.time() <= session.echo_guard_until_ts and _is_echo_transcript(transcript, session.last_assistant_text):
        transcript = ""
    if not transcript.strip():
        prompt = (
            "Ich habe dich nicht verstanden."
            if (session.language or "de").startswith("de")
            else "I didn't catch that."
        )
        session.last_assistant_text = prompt
        await _emit_assistant_text(ws, prompt, session.language)
        await _stream_tts_audio(ws, prompt, tts_provider, session)
        session.state = VoiceState.WAITING_USER
        await _emit_state(ws, session)
        session.wait_deadline_ts = time.time() + config.followup_prompt_ms / 1000.0
        return
    if is_stop_phrase(transcript):
        response = stop_phrase_response(session.language)
        session.last_assistant_text = response
        session.mission_status = None
        session.mission_followup_deadline_ts = None
        _apply_state(session, VoiceEvent.STOP)
        await _emit_state(ws, session)
        await _emit_assistant_text(ws, response, session.language)
        await _set_audio_policy_ducking(ws, session, True)
        await _stream_tts_audio(ws, response, tts_provider, session)
        await _set_audio_policy_ducking(ws, session, False)
        session.state = VoiceState.ENDING
        await _emit_state(ws, session)
        await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
        session.state = VoiceState.IDLE
        await _emit_state(ws, session)
        return
    try:
        response = await _run_assistant_command(
            client,
            headers,
            session.session_id,
            transcript,
            session.language,
        )
    except Exception as exc:
        fallback = _assistant_error_response(session.language)
        session.last_assistant_text = fallback
        await _emit_state(ws, session, error=f"Assistant error: {exc}")
        await _emit_assistant_text(ws, fallback, session.language)
        await _set_audio_policy_ducking(ws, session, True)
        await _stream_tts_audio(ws, fallback, tts_provider, session)
        await _set_audio_policy_ducking(ws, session, False)
        session.state = VoiceState.ENDING
        await _emit_state(ws, session)
        await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
        session.state = VoiceState.IDLE
        await _emit_state(ws, session)
        return
    response_text = _extract_response_text(response)
    _update_mission_followup_window(session, response)
    if not response_text:
        response_text = "Alles klar." if (session.language or "de").startswith("de") else "All right."
    session.last_assistant_text = response_text
    _apply_state(session, VoiceEvent.RESPONSE_READY)
    await _emit_state(ws, session)
    await _emit_assistant_text(ws, response_text, session.language)
    session.state = VoiceState.SPEAKING
    session.speaking_interrupt_ms = 0
    session.barge_in_requested = False
    session.barge_in_buffer.clear()
    await _emit_state(ws, session)
    text_only_fallback = os.getenv("VOICE_TEXT_ONLY_FALLBACK", "false").lower() == "true"
    if text_only_fallback:
        await ws.send_json(
            {
                "v": VOICE_PROTOCOL_VERSION,
                "type": "TTS_AUDIO_FRAME",
                "audio_format": "text",
                "sample_rate_hz": 0,
                "channels": 0,
                "data_base64": "",
                "is_final": True,
                "text": response_text,
            }
        )
    else:
        await _set_audio_policy_ducking(ws, session, True)
        barge_in = await _stream_tts_audio(ws, response_text, tts_provider, session)
        await _set_audio_policy_ducking(ws, session, False)
        session.echo_guard_until_ts = time.time() + VOICE_ECHO_GUARD_S
        if barge_in:
            session.barge_in_requested = False
            if session.barge_in_buffer:
                session.audio_buffer.extend(session.barge_in_buffer)
                session.barge_in_buffer.clear()
            session.tracker = AdaptiveSilenceTracker()
            speech_ms = _pcm_duration_ms(bytes(session.audio_buffer), session.sample_rate_hz, session.channels)
            if speech_ms > 0:
                session.tracker.update(is_speech=True, frame_ms=max(20, speech_ms), energy=BARGE_IN_ENERGY_THRESHOLD)
            _apply_state(session, VoiceEvent.USER_SPEECH)
            await _emit_state(ws, session)
            session.listening_started_ts = time.time()
            session.last_audio_ts = time.time()
            session.last_speech_ts = time.time()
            session.has_speech = True
            return
    await _start_waiting(session, ws, config)


async def _handle_text_command(
    ws: WebSocket,
    session: VoiceSession,
    client: httpx.AsyncClient,
    headers: dict[str, str],
    config: ConversationConfig,
    tts_provider: TTSProvider,
    text: str,
) -> None:
    session.last_user_text = text
    session.language = detect_language(text, session.language)
    tts_provider = _get_tts_provider(session.language)
    await _emit_transcript(ws, text, final=True, language=session.language)
    if _is_phantom_transcript(text) or _is_echo_transcript(text, session.last_assistant_text):
        text = ""
    if text and contains_stop_phrase(text):
        response = stop_phrase_response(session.language)
        session.last_assistant_text = response
        session.mission_status = None
        session.mission_followup_deadline_ts = None
        session.state = VoiceState.ENDING
        await _emit_state(ws, session)
        await _emit_assistant_text(ws, response, session.language)
        await _set_audio_policy_ducking(ws, session, True)
        await _stream_tts_audio(ws, response, tts_provider, session)
        await _set_audio_policy_ducking(ws, session, False)
        await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
        session.state = VoiceState.IDLE
        await _emit_state(ws, session)
        return
    session.state = VoiceState.THINKING
    await _emit_state(ws, session)
    try:
        response = await _run_assistant_command(
            client,
            headers,
            session.session_id,
            text,
            session.language,
        )
    except Exception as exc:
        fallback = _assistant_error_response(session.language)
        session.last_assistant_text = fallback
        await _emit_state(ws, session, error=f"Assistant error: {exc}")
        await _emit_assistant_text(ws, fallback, session.language)
        await _set_audio_policy_ducking(ws, session, True)
        await _stream_tts_audio(ws, fallback, tts_provider, session)
        await _set_audio_policy_ducking(ws, session, False)
        session.state = VoiceState.ENDING
        await _emit_state(ws, session)
        await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
        session.state = VoiceState.IDLE
        await _emit_state(ws, session)
        return
    response_text = _extract_response_text(response)
    _update_mission_followup_window(session, response)
    if not response_text:
        response_text = "Alles klar." if (session.language or "de").startswith("de") else "All right."
    session.last_assistant_text = response_text
    session.state = VoiceState.SPEAKING
    session.speaking_interrupt_ms = 0
    session.barge_in_requested = False
    session.barge_in_buffer.clear()
    await _emit_state(ws, session)
    await _emit_assistant_text(ws, response_text, session.language)
    await _set_audio_policy_ducking(ws, session, True)
    await _stream_tts_audio(ws, response_text, tts_provider, session)
    await _set_audio_policy_ducking(ws, session, False)
    session.echo_guard_until_ts = time.time() + VOICE_ECHO_GUARD_S
    await _start_waiting(session, ws, config)


@app.websocket("/ws/voice")
async def voice_ws(ws: WebSocket) -> None:
    await ws.accept()
    session = VoiceSession()
    config = ConversationConfig()
    tts_provider = _get_tts_provider(session.language)
    await _emit_state(ws, session)
    timeout = httpx.Timeout(120.0, connect=10.0, read=120.0, write=30.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        base_headers = await _get_auth_headers(client)
        headers = _augment_headers(base_headers, session.device_token)
        keepalive_task: asyncio.Task | None = None

        async def _start_keepalive() -> None:
            async def _loop():
                while True:
                    await asyncio.sleep(8.0)
                    if session.session_id is None:
                        continue
                    if session.state in {
                        VoiceState.WAKE_ARMED,
                        VoiceState.LISTENING_USER,
                        VoiceState.THINKING,
                        VoiceState.SPEAKING,
                        VoiceState.WAITING_USER,
                    }:
                        try:
                            await _send_wake_event(client, headers, session.session_id)
                        except Exception:
                            return
                    else:
                        return

            nonlocal keepalive_task
            if keepalive_task and not keepalive_task.done():
                return
            keepalive_task = asyncio.create_task(_loop())

        try:
            while True:
                timeout = 0.5
                if session.state == VoiceState.WAITING_USER and session.wait_deadline_ts:
                    timeout = max(0.2, session.wait_deadline_ts - time.time())
                if session.state == VoiceState.WAKE_ARMED and session.wake_deadline_ts:
                    timeout = max(0.2, session.wake_deadline_ts - time.time())
                try:
                    message = await asyncio.wait_for(ws.receive_text(), timeout=timeout)
                except asyncio.TimeoutError:
                    await _handle_timeout(ws, session, client, headers, config, tts_provider)
                    if session.state == VoiceState.ENDING:
                        await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
                        session.state = VoiceState.IDLE
                        await _emit_state(ws, session)
                    continue

                try:
                    payload = json.loads(message)
                except json.JSONDecodeError:
                    await _emit_state(ws, session, error="Invalid JSON")
                    continue

                event_type = payload.get("type")
                version = payload.get("v", VOICE_PROTOCOL_VERSION)
                if version != VOICE_PROTOCOL_VERSION:
                    await _emit_state(ws, session, error="Unsupported protocol version")
                    continue

                if event_type in {"wakeword", "WAKE"}:
                    text = payload.get("text", "")
                    if event_type == "wakeword" and not _matches_wakeword(text):
                        continue
                    session.client_session_id = payload.get("session_id") or payload.get("client_session_id")
                    session.language = payload.get("language") or session.language
                    device_token = payload.get("device_token")
                    if device_token:
                        session.device_token = device_token
                    headers = _augment_headers(base_headers, session.device_token)
                    if not headers.get("X-Device-Token"):
                        await _emit_state(ws, session, error="Missing device token")
                        await ws.close(code=1008)
                        return
                    try:
                        session.session_id = await _create_voice_session(client, headers)
                    except Exception:
                        session.session_id = None
                    session.state = VoiceState.WAKE_ARMED
                    session.prompt_sent = False
                    session.wait_deadline_ts = None
                    session.mission_status = None
                    session.mission_followup_deadline_ts = None
                    session.barge_in_requested = False
                    session.barge_in_buffer.clear()
                    session.wake_deadline_ts = time.time() + config.wake_armed_ms / 1000.0
                    await _emit_state(ws, session)
                    if session.session_id is not None:
                        await _send_wake_event(client, headers, session.session_id)
                    await _start_keepalive()
                    continue

                if event_type == "CANCEL":
                    await _send_cancel_event(client, headers, session.session_id)
                    await _set_audio_policy_ducking(ws, session, False)
                    session.mission_status = None
                    session.mission_followup_deadline_ts = None
                    session.state = VoiceState.ENDING
                    await _emit_state(ws, session)
                    await ws.send_json({"v": VOICE_PROTOCOL_VERSION, "type": "END"})
                    session.state = VoiceState.IDLE
                    await _emit_state(ws, session)
                    continue

                if event_type == "CLIENT_TTS_START":
                    session.client_tts_playing = True
                    session.state = VoiceState.SPEAKING
                    session.speaking_interrupt_ms = 0
                    session.barge_in_requested = False
                    session.barge_in_buffer.clear()
                    await _emit_state(ws, session)
                    continue

                if event_type == "CLIENT_TTS_END":
                    session.client_tts_playing = False
                    if session.state == VoiceState.SPEAKING:
                        await _start_waiting(session, ws, config)
                    continue

                if event_type in {"partial_transcript", "PARTIAL_TRANSCRIPT"}:
                    text = payload.get("text", "")
                    if text:
                        session.language = detect_language(text, session.language)
                        await _emit_transcript(ws, text, final=False, language=session.language)
                    continue

                if event_type in {"transcript", "COMMAND", "FINAL_TRANSCRIPT"}:
                    text = payload.get("text", "")
                    if session.state == VoiceState.IDLE:
                        if not _can_auto_resume_without_wake(session, text):
                            continue
                        if session.session_id is None:
                            try:
                                session.session_id = await _create_voice_session(client, headers)
                            except Exception:
                                session.session_id = None
                        if session.session_id is not None:
                            try:
                                await _send_wake_event(client, headers, session.session_id)
                            except Exception:
                                pass
                    await _handle_text_command(
                        ws,
                        session,
                        client,
                        headers,
                        config,
                        tts_provider,
                        text,
                    )
                    continue

                if event_type == "AUDIO_FRAME":
                    if session.client_tts_playing:
                        continue
                    data_b64 = payload.get("data_base64") or ""
                    if not data_b64:
                        continue
                    pcm_bytes = base64.b64decode(data_b64)
                    session.sample_rate_hz = int(payload.get("sample_rate_hz") or session.sample_rate_hz)
                    session.channels = int(payload.get("channels") or session.channels)
                    frame_ms = int(payload.get("frame_ms") or session.frame_ms)
                    session.frame_ms = frame_ms
                    now = time.time()
                    if session.state == VoiceState.SPEAKING:
                        _register_barge_in_audio(session, pcm_bytes, frame_ms)
                        continue
                    if session.state == VoiceState.WAKE_ARMED:
                        _apply_state(session, VoiceEvent.AUDIO_START)
                        session.listening_started_ts = now
                        session.audio_buffer.clear()
                        session.tracker = AdaptiveSilenceTracker()
                        session.has_speech = False
                        session.last_speech_ts = None
                        await _emit_state(ws, session)
                    if session.state == VoiceState.WAITING_USER:
                        _apply_state(session, VoiceEvent.USER_SPEECH)
                        session.listening_started_ts = now
                        session.audio_buffer.clear()
                        session.tracker = AdaptiveSilenceTracker()
                        session.has_speech = False
                        session.last_speech_ts = None
                        await _emit_state(ws, session)
                    if session.state != VoiceState.LISTENING_USER:
                        continue
                    session.audio_buffer.extend(pcm_bytes)
                    session.last_audio_ts = now
                    energy = _pcm_energy(pcm_bytes)
                    is_speech = energy >= session.tracker.energy_threshold()
                    session.tracker.update(is_speech=is_speech, frame_ms=frame_ms, energy=energy)
                    if is_speech:
                        session.last_speech_ts = now
                        session.has_speech = True
                    if session.listening_started_ts:
                        elapsed_ms = (now - session.listening_started_ts) * 1000.0
                        silence_ms = (
                            (now - session.last_speech_ts) * 1000.0 if session.last_speech_ts else 0.0
                        )
                        threshold = session.tracker.dynamic_silence_ms(config)
                        if session.has_speech and silence_ms >= threshold and elapsed_ms >= config.min_listen_ms:
                            if session.tracker.speech_ms() < config.min_speech_ms:
                                continue
                            await _finalize_utterance(ws, session, client, headers, config, tts_provider)
                            continue
                        if elapsed_ms >= config.max_listen_ms and silence_ms >= threshold:
                            if session.tracker.speech_ms() < config.min_speech_ms:
                                continue
                            await _finalize_utterance(ws, session, client, headers, config, tts_provider)
                            continue
                    await _maybe_emit_partial(ws, session, client, headers, config)
                    continue
        except WebSocketDisconnect:
            return
