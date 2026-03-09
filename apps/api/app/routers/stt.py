from __future__ import annotations

import io
import logging
import os
import wave
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from libs.core import models
from ..deps import get_db, require_device_scopes

router = APIRouter(prefix="/assistant", tags=["assistant"])
logger = logging.getLogger("jarvis.stt")

_pipes: dict[str, object] = {}
_DEFAULT_MODEL = os.getenv("JARVIS_STT_MODEL", "openai/whisper-large-v3")
_ALLOWED_MODELS = {
    "openai/whisper-small",
    "openai/whisper-medium",
    "openai/whisper-large-v3",
}
_FORCE_LANGUAGE_HINT = os.getenv("JARVIS_STT_FORCE_LANGUAGE_HINT", "false").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}


def _get_pipe(model_name: str):
    if model_name not in _pipes:
        try:
            from transformers import pipeline
        except Exception as exc:
            raise RuntimeError("transformers_not_available") from exc
        _pipes[model_name] = pipeline("automatic-speech-recognition", model=model_name, device="cpu")
    return _pipes[model_name]


def _decode_wav(upload: UploadFile):
    data = upload.file.read()
    with wave.open(io.BytesIO(data), "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise HTTPException(status_code=400, detail="Unsupported audio format")
    # Convert PCM16 to float32 list.
    import numpy as np
    audio = np.frombuffer(frames, dtype=np.int16).astype("float32") / 32768.0
    if n_channels > 1:
        audio = audio.reshape(-1, n_channels).mean(axis=1)
    return audio, framerate


@router.post("/stt")
def stt_transcribe(
    audio: UploadFile = File(...),
    language: str | None = Form(None),
    model: str | None = Form(None),
    session: Session = Depends(get_db),
    device_token: models.DeviceToken = Depends(require_device_scopes("voice:write")),
):
    if not audio:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing audio")
    try:
        audio_array, sample_rate = _decode_wav(audio)
        model_name = model if model in _ALLOWED_MODELS else _DEFAULT_MODEL
        try:
            pipe = _get_pipe(model_name)
        except Exception:
            fallback_model = "openai/whisper-small"
            pipe = _get_pipe(fallback_model)
        generate_kwargs = {}
        normalized_language = (language or "").split("-", 1)[0].lower().strip()
        # For mixed de/en speech, forcing a language harms recognition.
        # Keep hinting optional via env for strict single-language setups.
        if _FORCE_LANGUAGE_HINT and normalized_language in {"de", "en"}:
            generate_kwargs["language"] = normalized_language
            generate_kwargs["task"] = "transcribe"
        if generate_kwargs:
            result = pipe({"array": audio_array, "sampling_rate": sample_rate}, generate_kwargs=generate_kwargs)
        else:
            result = pipe({"array": audio_array, "sampling_rate": sample_rate})
        text = result.get("text") if isinstance(result, dict) else None
        return {"text": text}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("stt_failed")
        raise HTTPException(status_code=500, detail=f"stt_failed:{exc}") from exc
