from __future__ import annotations

import os
from typing import Any

import httpx


def _response_style(text: str, language: str) -> dict[str, object]:
    normalized = text.strip().lower()
    deep_triggers = (
        "warum", "wieso", "weshalb", "erkl??r", "erkl??re", "erkl??rung",
        "wie genau", "vergleich", "unterschied", "analyse", "details",
        "why", "explain", "how exactly", "compare", "difference", "analysis", "details"
    )
    wants_detail = any(trigger in normalized for trigger in deep_triggers)
    long_question = len(normalized.split()) >= 10
    if wants_detail or long_question:
        return {"max_sentences": 5, "tone": "detailed"}
    return {"max_sentences": 1, "tone": "brief"}


def generate_response(
    text: str,
    language_code: str | None = None,
    history: list[dict[str, str]] | None = None,
    context_md: str | None = None,
) -> str | None:
    if not text.strip():
        return None

    url = _resolve_ollama_url()
    model = os.getenv("OLLAMA_MODEL", "llama3.1:8b")
    language = (language_code or "de").split("-", 1)[0].lower()
    style = _response_style(text, language)
    system_prompt = _system_prompt(language, int(style["max_sentences"]))

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    if context_md:
        trimmed = context_md.strip()
        if len(trimmed) > 1200:
            trimmed = trimmed[:1200].rstrip() + "..."
        messages.append({"role": "system", "content": f"Context:\n{trimmed}"})
    if history:
        # Keep only the most recent turns to limit prompt size.
        for entry in history[-8:]:
            role = entry.get("role")
            content = entry.get("content")
            if role in {"user", "assistant"} and content:
                messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": text})

    payload: dict[str, Any] = {
        "model": model,
        "stream": False,
        "messages": messages,
        "options": {
            "temperature": float(os.getenv("OLLAMA_TEMPERATURE", "0.4")),
            "top_p": float(os.getenv("OLLAMA_TOP_P", "0.9")),
            "num_predict": int(
                os.getenv("OLLAMA_NUM_PREDICT_LONG", "220")
            ) if style["tone"] == "detailed" else int(os.getenv("OLLAMA_NUM_PREDICT", "120")),
        },
    }

    try:
        response = httpx.post(
            f"{url}/api/chat",
            json=payload,
            timeout=httpx.Timeout(30.0),
        )
        response.raise_for_status()
        body = response.json()
        message = body.get("message") or {}
        content = (message.get("content") or "").strip()
        return content or None
    except (httpx.RequestError, httpx.HTTPStatusError, ValueError):
        return None


def _resolve_ollama_url() -> str:
    env_url = os.getenv("OLLAMA_URL")
    if env_url:
        return env_url.rstrip("/")
    if os.path.exists("/.dockerenv"):
        return "http://host.docker.internal:11434"
    return "http://127.0.0.1:11434"


def _system_prompt(language: str, max_sentences: int) -> str:
    if language == "de":
        return (
            "Du bist Jarvis, ein hilfreicher Assistent. Antworte sehr kurz (1-3 Sätze), "
            "konzentriere dich nur auf die konkrete Nutzerfrage. Keine Vorschlagslisten, "
            "keine Zusatzoptionen, kein Smalltalk. "
            "Wenn dir Daten oder Integrationen fehlen (z.B. Wetter, News), sage das klar "
            "und frage nach der fehlenden Integration."
        )
    return (
        f"You are Jarvis, the user's personal local assistant. Respond in at most {max_sentences} sentences. "
        "If it fits in one sentence, use one. No smalltalk, no filler, "
        "no suggestion lists, no meta-explanations, no 'as an AI' or 'let me know'. "
        "Sound human, direct, and calm. Match the user's tone. "
        "If information is missing, ask one short, concrete follow-up question."
    )

