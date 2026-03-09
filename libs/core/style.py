from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import language, models


@dataclass
class ToneValidationResult:
    score: int
    violations: list[str]
    suggested_edits: list[str]


@dataclass
class ToneContext:
    situation: str
    counterpart_style: models.CommunicationStyle | None = None
    counterpart_relationship: str | None = None


@dataclass
class ToneEnforcement:
    message: str
    language: str
    variant: str
    validation: ToneValidationResult
    rationale: str = ""


def ensure_default_tone_profile(session, user_id: int) -> models.ToneProfile:
    profile = (
        session.query(models.ToneProfile)
        .filter(models.ToneProfile.user_id == user_id, models.ToneProfile.name == "neutral_professional")
        .first()
    )
    if profile:
        return profile
    profile = models.ToneProfile(
        user_id=user_id,
        name="neutral_professional",
        rules_json={
            "formality": 70,
            "warmth": 40,
            "brevity": 60,
            "directness": 70,
            "greeting_templates_en": ["Hello {name},", "Hi {name},", "Hello,"],
            "greeting_templates_de": ["Hallo {name},", "Guten Tag {name},", "Hallo,"],
            "closing_templates_en": ["Best regards,", "Thanks,", "Kind regards,"],
            "closing_templates_de": ["Viele Grüße,", "Danke,", "Mit freundlichen Grüßen,"],
            "forbidden_phrases": ["ASAP"],
            "signature_template_en": "Best,\nJarvis",
            "signature_template_de": "Viele Grüße\nJarvis",
        },
    )
    session.add(profile)
    session.flush()
    return profile


def get_or_create_tone_profile(session, user_id: int, name: str, rules_json: dict) -> models.ToneProfile:
    profile = (
        session.query(models.ToneProfile)
        .filter(models.ToneProfile.user_id == user_id, models.ToneProfile.name == name)
        .first()
    )
    if profile:
        profile.rules_json = rules_json
        session.add(profile)
        return profile
    profile = models.ToneProfile(user_id=user_id, name=name, rules_json=rules_json)
    session.add(profile)
    session.flush()
    return profile


def validate_tone(
    text: str,
    tone_profile: models.ToneProfile,
    language: str = "en",
) -> ToneValidationResult:
    rules = tone_profile.rules_json or {}
    violations: list[str] = []
    suggested_edits: list[str] = []
    score = 100

    forbidden = rules.get("forbidden_phrases", [])
    lowered = text.lower()
    for phrase in forbidden:
        if phrase.lower() in lowered:
            violations.append(f"Forbidden phrase: {phrase}")
            suggested_edits.append(f"Remove '{phrase}'.")
            score -= 20

    greetings = _select_templates(rules, "greeting_templates", language, [])
    closings = _select_templates(rules, "closing_templates", language, [])
    if greetings and not any(text.strip().startswith(greet.split("{")[0].strip()) for greet in greetings):
        violations.append("Missing preferred greeting.")
        suggested_edits.append("Add a greeting line.")
        score -= 5
    if closings and not any(closing in text for closing in closings):
        violations.append("Missing preferred closing.")
        suggested_edits.append("Add a closing line.")
        score -= 5

    brevity = int(rules.get("brevity", 50))
    word_count = len(text.split())
    if brevity >= 70 and word_count > 80:
        violations.append("Too long for brevity preference.")
        suggested_edits.append("Shorten the response.")
        score -= 10
    if brevity <= 30 and word_count < 40:
        violations.append("Too short for detailed preference.")
        suggested_edits.append("Add more detail.")
        score -= 5

    warmth = int(rules.get("warmth", 50))
    if warmth >= 70 and not any(word in lowered for word in ["thanks", "appreciate", "glad"]):
        violations.append("Warmth cue missing.")
        suggested_edits.append("Add a warm acknowledgment.")
        score -= 5

    directness = int(rules.get("directness", 50))
    if directness >= 70 and "?" in text:
        violations.append("Directness preference suggests fewer questions.")
        suggested_edits.append("Replace questions with statements.")
        score -= 5

    score = max(0, min(100, score))
    return ToneValidationResult(score=score, violations=violations, suggested_edits=suggested_edits)


def compose_message(
    tone_profile: models.ToneProfile,
    recipient_name: str,
    stance: str,
    constraints: str | None,
    variant: str,
    language: str = "en",
) -> str:
    rules = tone_profile.rules_json or {}
    greetings = _select_templates(rules, "greeting_templates", language, ["Hello {name},"])
    closings = _select_templates(rules, "closing_templates", language, ["Best regards,"])
    signature = _select_template(rules, "signature_template", language, "Best,\nJarvis")

    if variant == "direct":
        greeting = greetings[-1].format(name=recipient_name or "there")
        closing = closings[0]
        body = f"{stance.capitalize()}."
    elif variant == "warm":
        greeting = greetings[1].format(name=recipient_name or "there") if len(greetings) > 1 else greetings[0]
        closing = closings[-1]
        body = f"Thanks for the update. {stance.capitalize()}."
    else:
        greeting = greetings[0].format(name=recipient_name or "there")
        closing = closings[0]
        body = f"{stance.capitalize()}."

    if constraints:
        body = f"{body} {constraints}"

    return "\n".join([greeting, "", body, "", closing, signature])


def enforce_tone(
    text: str,
    tone_profile: models.ToneProfile,
    recipient_name: str,
    stance: str,
    constraints: str | None,
    variant: str,
    language: str = "en",
    threshold: int = 85,
) -> tuple[str, ToneValidationResult]:
    current = text
    result = validate_tone(current, tone_profile, language=language)
    attempts = 0
    while result.score < threshold and attempts < 3:
        current = compose_message(tone_profile, recipient_name, stance, constraints, variant, language=language)
        result = validate_tone(current, tone_profile, language=language)
        attempts += 1
    return current, result


def enforce_response_style(
    tone_profile: models.ToneProfile,
    recipient_name: str,
    stance: str,
    constraints: str | None,
    input_text: str,
    context: ToneContext,
    work_style: models.WorkStyleProfile | None = None,
    behavior: models.UserBehaviorModel | None = None,
    explicit_variant: str | None = None,
) -> ToneEnforcement:
    message_language = resolve_response_language(input_text, work_style)
    variant = explicit_variant or resolve_tone_variant(context, behavior)
    base = compose_message(
        tone_profile,
        recipient_name=recipient_name,
        stance=stance,
        constraints=constraints,
        variant=variant,
        language=message_language,
    )
    message, result = enforce_tone(
        base,
        tone_profile,
        recipient_name,
        stance,
        constraints,
        variant,
        language=message_language,
    )
    rationale = explain_response(
        language=message_language,
        variant=variant,
        context=context,
        work_style=work_style,
        behavior=behavior,
    )
    return ToneEnforcement(
        message=message,
        language=message_language,
        variant=variant,
        validation=result,
        rationale=rationale,
    )


def resolve_response_language(
    input_text: str,
    work_style: models.WorkStyleProfile | None = None,
) -> str:
    if input_text:
        resolved, uncertain = language.resolve_language(input_text)
        if uncertain:
            preferred = _preferred_language(work_style)
            return preferred or resolved
        return resolved
    return _preferred_language(work_style) or "en"


def resolve_tone_variant(
    context: ToneContext,
    behavior: models.UserBehaviorModel | None = None,
) -> str:
    variant = "safe"
    if context.situation == "stress":
        variant = "direct"
    elif context.situation == "private":
        variant = "warm"

    if context.counterpart_style == models.CommunicationStyle.FORMAL:
        variant = "safe"
    elif context.counterpart_style == models.CommunicationStyle.LOOSE:
        variant = "warm"

    relationship = (context.counterpart_relationship or "").lower()
    if relationship in {"family", "friend", "partner"}:
        variant = "warm"
    if relationship in {"client", "vendor", "manager", "investor"}:
        variant = "safe"

    if behavior:
        style = behavior.writing_style_json or {}
        if int(style.get("more_brief", 0)) >= 3:
            variant = "direct"
        more_formal = int(style.get("more_formal", 0))
        less_formal = int(style.get("less_formal", 0))
        if more_formal >= 2 and more_formal > less_formal:
            variant = "safe"
        if less_formal >= 2 and less_formal > more_formal:
            variant = "warm"
    return variant


def infer_situation(text: str, relationship: str | None = None) -> str:
    lowered = text.lower()
    if any(token in lowered for token in ("urgent", "asap", "sofort", "kritisch", "stress")):
        return "stress"
    relationship = (relationship or "").lower()
    if relationship in {"family", "friend", "partner"}:
        return "private"
    return "work"


def explain_response(
    language: str,
    variant: str,
    context: ToneContext,
    work_style: models.WorkStyleProfile | None = None,
    behavior: models.UserBehaviorModel | None = None,
) -> str:
    reasons = [f"Language set to '{language}' based on the input text."]
    if context.situation:
        reasons.append(f"Situation classified as '{context.situation}'.")
    if context.counterpart_style:
        reasons.append(f"Counterpart communication style: {context.counterpart_style.value}.")
    if context.counterpart_relationship:
        reasons.append(f"Counterpart relationship: {context.counterpart_relationship}.")
    if work_style and work_style.language_preference_json:
        reasons.append("Applied your saved language preferences.")
    if behavior:
        style_counts = behavior.writing_style_json or {}
        if style_counts:
            reasons.append("Adjusted tone based on your historical edits.")
    reasons.append(f"Tone variant selected: '{variant}'.")
    return " ".join(reasons)


def _select_templates(
    rules: dict,
    key: str,
    language: str,
    default: list[str],
) -> list[str]:
    language_key = f"{key}_{language}"
    if language_key in rules:
        return rules.get(language_key, default)
    return rules.get(key, default)


def _select_template(
    rules: dict,
    key: str,
    language: str,
    default: str,
) -> str:
    language_key = f"{key}_{language}"
    if language_key in rules:
        return rules.get(language_key, default)
    return rules.get(key, default)


def _preferred_language(work_style: models.WorkStyleProfile | None) -> str | None:
    if not work_style:
        return None
    prefs = work_style.language_preference_json or {}
    return prefs.get("default") or prefs.get("preferred")

