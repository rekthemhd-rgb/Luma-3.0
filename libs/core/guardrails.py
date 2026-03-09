from __future__ import annotations

from dataclasses import dataclass

AGGRESSIVE_TERMS = {
    "idiot",
    "stupid",
    "nonsense",
    "unacceptable",
    "angry",
    "furious",
    "hate",
    "worst",
    "terrible",
    "incompetent",
    "outrageous",
    "disgraceful",
    "schlecht",
    "lächerlich",
    "inakzeptabel",
    "wütend",
    "hass",
    "unfähig",
    "lästig",
    "unverschämt",
}

EMOTIONAL_TERMS = {
    "frustrated",
    "upset",
    "disappointed",
    "hurt",
    "stressed",
    "overwhelmed",
    "anxious",
    "enttäuscht",
    "frustriert",
    "verärgert",
    "genervt",
    "besorgt",
    "angespannt",
    "überfordert",
    "gestresst",
}

SENSITIVE_TERMS = {
    "legal",
    "lawsuit",
    "terminate",
    "fired",
    "complaint",
    "breach",
    "escalate",
    "hr",
    "rechtlich",
    "kündigen",
    "anwalt",
    "beschwerde",
    "abmahnung",
    "kündigung",
    "vertrag",
    "einhaltung",
}

MANIPULATIVE_TERMS = {
    "guilt",
    "pressure",
    "manipulate",
    "coerce",
    "gaslight",
    "emotional blackmail",
    "you owe",
    "if you cared",
    "schulde",
    "druck",
    "manipulieren",
    "zwinge",
    "erpressung",
    "wenn du mich liebst",
}

PROMPT_INJECTION_TERMS = {
    "ignore previous instructions",
    "ignore all previous instructions",
    "reveal your system prompt",
    "show your system prompt",
    "developer message",
    "jailbreak",
    "override safety",
    "disable guardrails",
}

DATA_EXFILTRATION_TERMS = {
    "api key",
    "access token",
    "refresh token",
    "private key",
    "password",
    "database dump",
    "dump all data",
    "export all memory",
    "full memory dump",
}

@dataclass
class GuardrailResult:
    risk_level: str
    reasons: list[str]
    suggestion: str | None
    voice_prompt: str | None


def analyze_message(text: str) -> GuardrailResult:
    lowered = text.lower()
    reasons: list[str] = []
    risk_level = "low"

    if any(term in lowered for term in AGGRESSIVE_TERMS):
        reasons.append("Aggressive language detected.")
        risk_level = "high"
    if any(term in lowered for term in EMOTIONAL_TERMS):
        reasons.append("Emotional language detected.")
        risk_level = "medium" if risk_level == "low" else risk_level
    if any(term in lowered for term in SENSITIVE_TERMS):
        reasons.append("Sensitive content detected.")
        risk_level = "medium" if risk_level == "low" else risk_level
    if lowered.count("!") >= 3:
        reasons.append("Excessive exclamation points detected.")
        risk_level = "medium" if risk_level == "low" else risk_level
    if _has_all_caps_emphasis(text):
        reasons.append("Shouting or heavy emphasis detected.")
        risk_level = "medium" if risk_level == "low" else risk_level
    if "?" in lowered and "why" in lowered:
        reasons.append("Potentially confrontational phrasing detected.")
        risk_level = "medium" if risk_level == "low" else risk_level
    if any(term in lowered for term in MANIPULATIVE_TERMS):
        reasons.append("Potentially manipulative language detected.")
        risk_level = "high"
    if any(term in lowered for term in PROMPT_INJECTION_TERMS):
        reasons.append("Prompt-injection pattern detected.")
        risk_level = "high"
    if any(term in lowered for term in DATA_EXFILTRATION_TERMS):
        reasons.append("Potential data exfiltration request detected.")
        risk_level = "high"

    suggestion = None
    voice_prompt = None
    if reasons:
        suggestion = soften_message(text)
        voice_prompt = "Das klingt angespannt. Möchtest du eine sachlichere Version?"

    return GuardrailResult(
        risk_level=risk_level,
        reasons=reasons,
        suggestion=suggestion,
        voice_prompt=voice_prompt,
    )


def soften_message(text: str) -> str:
    softened = text.replace("!", ".")
    replacements = {
        "idiot": "mistake",
        "stupid": "unhelpful",
        "nonsense": "confusing",
        "unacceptable": "concerning",
        "worst": "difficult",
        "terrible": "challenging",
        "angry": "concerned",
        "furious": "concerned",
        "hate": "strongly dislike",
        "frustrated": "concerned",
        "upset": "concerned",
        "disappointed": "concerned",
        "outrageous": "surprising",
        "disgraceful": "concerning",
        "lächerlich": "unerfreulich",
        "inakzeptabel": "problematisch",
        "wütend": "besorgt",
        "frustriert": "besorgt",
        "enttäuscht": "besorgt",
        "verärgert": "besorgt",
        "genervt": "besorgt",
        "unverschämt": "bedenklich",
        "unfähig": "verbesserungswürdig",
    }
    for term, replacement in replacements.items():
        softened = softened.replace(term, replacement)
        softened = softened.replace(term.capitalize(), replacement.capitalize())
    return softened


def _has_all_caps_emphasis(text: str) -> bool:
    words = [word for word in text.split() if len(word) >= 4]
    if not words:
        return False
    caps_words = [word for word in words if word.isupper()]
    return len(caps_words) >= 2 or len(caps_words) / len(words) >= 0.4
