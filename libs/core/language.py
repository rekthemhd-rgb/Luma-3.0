from __future__ import annotations

from dataclasses import dataclass
import re

import langid

SUPPORTED_LANGUAGES = {"en", "de"}


@dataclass
class LanguageDetectionResult:
    language: str
    confidence: float
    mixed: bool
    is_uncertain: bool


def detect_language(text: str) -> LanguageDetectionResult:
    cleaned = text.strip()
    if not cleaned:
        return LanguageDetectionResult(language="en", confidence=0.0, mixed=False, is_uncertain=True)

    lang, confidence = langid.classify(cleaned)
    lang = lang if lang in SUPPORTED_LANGUAGES else "en"

    sentences = [segment.strip() for segment in re.split(r"[.!?]+", cleaned) if segment.strip()]
    counts = {"en": 0, "de": 0}
    for sentence in sentences:
        detected, _ = langid.classify(sentence)
        if detected in counts:
            counts[detected] += 1

    mixed = sum(1 for value in counts.values() if value) > 1
    dominant = lang
    if any(counts.values()):
        dominant = max(counts, key=counts.get)

    confidence_threshold = 0.85
    is_uncertain = confidence < confidence_threshold
    if mixed:
        delta = abs(counts["en"] - counts["de"])
        is_uncertain = is_uncertain or delta <= 1

    return LanguageDetectionResult(
        language=dominant,
        confidence=confidence,
        mixed=mixed,
        is_uncertain=is_uncertain,
    )


def resolve_language(text: str, fallback: str | None = None) -> tuple[str, bool]:
    result = detect_language(text)
    if result.is_uncertain and fallback in SUPPORTED_LANGUAGES:
        # If we have a trusted fallback (e.g., user default), treat it as certain
        # to avoid repeatedly prompting for language.
        return fallback, False
    return result.language, result.is_uncertain
