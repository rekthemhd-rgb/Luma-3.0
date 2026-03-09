from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from libs.core import language as language_tools


class VoiceState(str, Enum):
    IDLE = "IDLE"
    WAKE_ARMED = "WAKE_ARMED"
    LISTENING_USER = "LISTENING_USER"
    THINKING = "THINKING"
    SPEAKING = "SPEAKING"
    WAITING_USER = "WAITING_USER"
    ENDING = "ENDING"


class VoiceEvent(str, Enum):
    WAKE = "WAKE"
    AUDIO_START = "AUDIO_START"
    UTTERANCE_END = "UTTERANCE_END"
    RESPONSE_READY = "RESPONSE_READY"
    TTS_DONE = "TTS_DONE"
    USER_SPEECH = "USER_SPEECH"
    TIMEOUT = "TIMEOUT"
    STOP = "STOP"
    END = "END"


TRANSITIONS: dict[VoiceState, dict[VoiceEvent, VoiceState]] = {
    VoiceState.IDLE: {
        VoiceEvent.WAKE: VoiceState.WAKE_ARMED,
    },
    VoiceState.WAKE_ARMED: {
        VoiceEvent.AUDIO_START: VoiceState.LISTENING_USER,
        VoiceEvent.TIMEOUT: VoiceState.ENDING,
        VoiceEvent.STOP: VoiceState.ENDING,
    },
    VoiceState.LISTENING_USER: {
        VoiceEvent.UTTERANCE_END: VoiceState.THINKING,
        VoiceEvent.STOP: VoiceState.ENDING,
    },
    VoiceState.THINKING: {
        VoiceEvent.RESPONSE_READY: VoiceState.SPEAKING,
        VoiceEvent.STOP: VoiceState.ENDING,
    },
    VoiceState.SPEAKING: {
        VoiceEvent.TTS_DONE: VoiceState.WAITING_USER,
        VoiceEvent.USER_SPEECH: VoiceState.LISTENING_USER,
        VoiceEvent.STOP: VoiceState.ENDING,
    },
    VoiceState.WAITING_USER: {
        VoiceEvent.USER_SPEECH: VoiceState.LISTENING_USER,
        VoiceEvent.TIMEOUT: VoiceState.ENDING,
        VoiceEvent.STOP: VoiceState.ENDING,
    },
    VoiceState.ENDING: {
        VoiceEvent.END: VoiceState.IDLE,
    },
}


def apply_transition(state: VoiceState, event: VoiceEvent) -> VoiceState:
    return TRANSITIONS.get(state, {}).get(event, state)


@dataclass
class ConversationConfig:
    base_silence_ms: int = 650
    min_silence_ms: int = 450
    max_silence_ms: int = 1100
    max_listen_ms: int = 12_000
    min_listen_ms: int = 500
    wake_armed_ms: int = 2_500
    keep_alive_min_ms: int = 12_000
    keep_alive_max_ms: int = 18_000
    followup_prompt_ms: int = 6_000
    min_speech_ms: int = 300


@dataclass
class AdaptiveSilenceTracker:
    window_ms: int = 2_000
    _speech_ms: int = 0
    _total_ms: int = 0
    _noise_floor: float = 120.0

    def update(self, *, is_speech: bool, frame_ms: int, energy: float) -> None:
        self._total_ms += frame_ms
        if is_speech:
            self._speech_ms += frame_ms
        else:
            self._noise_floor = 0.9 * self._noise_floor + 0.1 * energy
        if self._total_ms > self.window_ms:
            overflow = self._total_ms - self.window_ms
            self._total_ms -= overflow
            speech_decay = int((overflow / self.window_ms) * self._speech_ms)
            self._speech_ms = max(0, self._speech_ms - speech_decay)

    def speech_ratio(self) -> float:
        if self._total_ms <= 0:
            return 0.0
        return self._speech_ms / float(self._total_ms)

    def speech_ms(self) -> int:
        return self._speech_ms

    def total_ms(self) -> int:
        return self._total_ms

    def noise_floor(self) -> float:
        return self._noise_floor

    def dynamic_silence_ms(self, config: ConversationConfig) -> int:
        ratio = self.speech_ratio()
        if ratio >= 0.7:
            return config.min_silence_ms
        if ratio <= 0.25:
            return config.max_silence_ms
        span = config.max_silence_ms - config.min_silence_ms
        scaled = config.max_silence_ms - (ratio - 0.25) / 0.45 * span
        return int(max(config.min_silence_ms, min(config.max_silence_ms, scaled)))

    def energy_threshold(self) -> float:
        return max(120.0, self._noise_floor * 2.0)


STOP_PHRASES_DE = {
    "stop",
    "stopp",
    "danke",
    "das war's",
    "das wars",
    "passt",
    "genug",
}

STOP_PHRASES_EN = {
    "stop",
    "thanks",
    "that's all",
    "thats all",
    "cancel",
    "goodbye",
}


def is_stop_phrase(text: str | None) -> bool:
    if not text:
        return False
    normalized = text.strip().lower()
    normalized = normalized.replace("’", "'").replace("`", "'")
    phrases = STOP_PHRASES_DE | STOP_PHRASES_EN
    for phrase in phrases:
        if normalized == phrase:
            return True
        if normalized.startswith(f"{phrase} "):
            return True
        if normalized.endswith(f" {phrase}"):
            return True
        if f" {phrase} " in normalized:
            return True
    return False


def contains_stop_phrase(text: str | None) -> bool:
    if not text:
        return False
    normalized = text.strip().lower().replace("’", "'").replace("`", "'")
    phrases = STOP_PHRASES_DE | STOP_PHRASES_EN
    for phrase in phrases:
        if normalized == phrase:
            return True
        if normalized.startswith(f"{phrase} ") or normalized.endswith(f" {phrase}"):
            return True
        if f" {phrase} " in normalized:
            return True
    return False


def stop_phrase_response(language_code: str | None) -> str:
    language = (language_code or "de").split("-", 1)[0].lower()
    return "Alles klar." if language == "de" else "All right."


def detect_language(text: str | None, fallback: str | None = None) -> str:
    if not text:
        return (fallback or "de").split("-", 1)[0].lower()
    resolved, _uncertain = language_tools.resolve_language(text, fallback=fallback)
    if resolved:
        return resolved
    return (fallback or "de").split("-", 1)[0].lower()


def estimate_wait_timeout_ms(response_text: str | None, config: ConversationConfig) -> int:
    if not response_text:
        return config.keep_alive_min_ms
    words = len(response_text.split())
    if words <= 6:
        return config.keep_alive_min_ms
    if words >= 18:
        return config.keep_alive_max_ms
    scale = (words - 6) / 12.0
    return int(config.keep_alive_min_ms + scale * (config.keep_alive_max_ms - config.keep_alive_min_ms))


def split_sentences(text: str) -> list[str]:
    if not text:
        return [""]
    sentences: list[str] = []
    buff: list[str] = []
    for ch in text:
        buff.append(ch)
        if ch in {".", "!", "?"}:
            segment = "".join(buff).strip()
            if segment:
                sentences.append(segment)
            buff = []
    remainder = "".join(buff).strip()
    if remainder:
        sentences.append(remainder)
    return sentences or [text]


def validate_ws_payload(payload: dict, *, direction: str) -> bool:
    required = {"v", "type"}
    if not required.issubset(payload):
        return False
    if direction == "server":
        if payload["type"] in {"STATE_UPDATE", "PARTIAL_TRANSCRIPT", "FINAL_TRANSCRIPT", "ASSISTANT_TEXT"}:
            return "ts" in payload
    if direction == "client":
        if payload["type"] == "AUDIO_FRAME":
            return "data_base64" in payload
    return True
