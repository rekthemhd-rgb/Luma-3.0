from __future__ import annotations

from dataclasses import dataclass
import json
import re

from libs.core import local_llm, models

TRANSACTIONAL_KEYWORDS = {
    "rechnung", "invoice", "payment", "zahlung", "ueberweisung", "bank", "konto",
    "vertrag", "contract", "buchung", "order", "bestellung", "lieferung", "receipt",
    "security", "verification", "reset", "pin", "steuer", "amt", "behoerde",
    "deadline", "frist", "due", "overdue", "kuendigung",
}
IMPORTANT_HINTS = {
    "deadline", "frist", "due", "overdue", "asap", "urgent", "wichtig", "termin",
    "meeting", "interview", "angebot", "vertrag", "invoice", "rechnung", "zahlung",
}
LOW_IMPORTANCE_HINTS = {
    "newsletter", "angebot", "promo", "sale", "discount", "werben", "marketing", "deal",
}


@dataclass
class TriageDecision:
    category: str
    importance: int
    action: str
    confidence: float
    should_reply: bool
    summary: str | None
    reasons: list[str]


def triage_inbox(
    session,
    user: models.User,
    messages: list,
    user_email: str | None,
) -> list[tuple[object, TriageDecision]]:
    results: list[tuple[object, TriageDecision]] = []
    for message in messages:
        decision = triage_message(session, user, message, user_email)
        results.append((message, decision))
    return results


def triage_message(session, user: models.User, message, user_email: str | None) -> TriageDecision:
    subject = getattr(message, "subject", "") or ""
    snippet = getattr(message, "snippet", "") or ""
    sender = getattr(message, "from_email", "") or ""
    headers = getattr(message, "headers", None) or {}
    label_ids = set((getattr(message, "label_ids", None) or []))

    sender_replied_before = _sender_replied_before(session, user.id, sender)

    heuristic = _heuristic_classify(subject, snippet, sender, headers, label_ids, sender_replied_before)
    llm = _llm_classify(subject, snippet, sender, sender_replied_before)

    decision = _merge_decisions(heuristic, llm)

    if decision.category == "important":
        decision.summary = _summarize_email(subject, snippet, sender)
    else:
        decision.summary = None

    return decision


def _sender_replied_before(session, user_id: int, sender: str) -> bool:
    if not sender:
        return False
    normalized = _extract_email(sender)
    signals = (
        session.query(models.UserSignal)
        .filter(
            models.UserSignal.user_id == user_id,
            models.UserSignal.event_type == "email_reply",
        )
        .order_by(models.UserSignal.created_at.desc())
        .limit(250)
        .all()
    )
    for signal in signals:
        payload = signal.payload_json or {}
        recipients = payload.get("recipients") or []
        if normalized in recipients:
            return True
    return False


def _heuristic_classify(
    subject: str,
    snippet: str,
    sender: str,
    headers: dict[str, str],
    label_ids: set[str],
    sender_replied_before: bool,
) -> TriageDecision:
    text = f"{subject} {snippet}".lower()
    reasons: list[str] = []
    importance = 25
    should_reply = False

    if sender_replied_before:
        importance = max(importance, 80)
        reasons.append("sender_replied_before")

    if label_ids.intersection({"SPAM", "CATEGORY_PROMOTIONS"}):
        importance = min(importance, 15)
        reasons.append("gmail_label")

    if _has_list_unsubscribe(headers):
        reasons.append("list_unsubscribe")
        importance = min(importance, 20)

    if any(word in text for word in TRANSACTIONAL_KEYWORDS):
        importance = max(importance, 85)
        reasons.append("transactional_keyword")

    if any(word in text for word in IMPORTANT_HINTS):
        importance = max(importance, 70)
        reasons.append("important_keyword")

    if any(word in text for word in LOW_IMPORTANCE_HINTS):
        importance = min(importance, 25)
        reasons.append("low_importance_keyword")

    if "?" in snippet or "?" in subject:
        should_reply = True
        importance = max(importance, 60)
        reasons.append("question_mark")

    category = "medium"
    action = "keep"
    confidence = 0.55
    if importance >= 80:
        category = "important"
        action = "keep"
        confidence = 0.7
    elif importance <= 20 and ("list_unsubscribe" in reasons or "low_importance_keyword" in reasons):
        category = "newsletter"
        action = "delete"
        confidence = 0.7
    elif importance <= 25:
        category = "low"
        action = "archive"
        confidence = 0.6

    return TriageDecision(
        category=category,
        importance=importance,
        action=action,
        confidence=confidence,
        should_reply=should_reply,
        summary=None,
        reasons=reasons,
    )


def _llm_classify(subject: str, snippet: str, sender: str, sender_replied_before: bool) -> TriageDecision | None:
    prompt = (
        "Classify this email for inbox triage. Return JSON only. "
        "Fields: category (spam|newsletter|low|medium|important), importance (0-100), "
        "action (delete|archive|keep), should_reply (true/false), confidence (0-1), reasons (list). "
        "Rules: newsletters/promotions can be delete, transactional/bank/invoice/deadline are important. "
        "If sender_replied_before is true, treat as important. "
        f"sender_replied_before={sender_replied_before}\n"
        f"From: {sender}\n"
        f"Subject: {subject}\n"
        f"Snippet: {snippet}\n"
    )
    raw = local_llm.generate_response(prompt, language_code="en")
    if not raw:
        return None
    data = _parse_json(raw)
    if not data:
        return None
    try:
        category = str(data.get("category", "medium")).lower()
        importance = int(float(data.get("importance", 50)))
        action = str(data.get("action", "keep")).lower()
        should_reply = bool(data.get("should_reply", False))
        confidence = float(data.get("confidence", 0.5))
        reasons = [str(r) for r in (data.get("reasons") or [])]
    except Exception:
        return None
    if category not in {"spam", "newsletter", "low", "medium", "important"}:
        category = "medium"
    if action not in {"delete", "archive", "keep"}:
        action = "keep"
    importance = max(0, min(100, importance))
    confidence = max(0.0, min(1.0, confidence))
    return TriageDecision(
        category=category,
        importance=importance,
        action=action,
        confidence=confidence,
        should_reply=should_reply,
        summary=None,
        reasons=reasons,
    )


def _merge_decisions(heuristic: TriageDecision, llm: TriageDecision | None) -> TriageDecision:
    if not llm:
        return heuristic
    if llm.action == "delete" and llm.confidence < 0.85:
        llm.action = "archive" if llm.category in {"low", "medium"} else "keep"
    importance = int(round((heuristic.importance + llm.importance) / 2))
    confidence = max(heuristic.confidence, llm.confidence)
    category = llm.category
    action = llm.action
    should_reply = llm.should_reply or heuristic.should_reply
    reasons = list(dict.fromkeys((heuristic.reasons or []) + (llm.reasons or [])))

    if heuristic.category == "important" or heuristic.importance >= 85:
        category = "important"
        action = "keep"
        confidence = max(confidence, 0.7)

    return TriageDecision(
        category=category,
        importance=importance,
        action=action,
        confidence=confidence,
        should_reply=should_reply,
        summary=None,
        reasons=reasons,
    )


def _summarize_email(subject: str, snippet: str, sender: str) -> str | None:
    prompt = (
        "Summarize this email in 1-2 sentences, German if content looks German, otherwise English. "
        "Be factual, no guesses.\n"
        f"From: {sender}\nSubject: {subject}\nSnippet: {snippet}\n"
    )
    return local_llm.generate_response(prompt, language_code="de")


def _parse_json(text: str) -> dict | None:
    try:
        return json.loads(text)
    except Exception:
        pass
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except Exception:
        return None


def _extract_email(address: str) -> str:
    if "<" in address and ">" in address:
        return address.split("<", 1)[1].split(">", 1)[0].strip().lower()
    return address.strip().lower()


def _has_list_unsubscribe(headers: dict[str, str]) -> bool:
    return bool(headers.get("list-unsubscribe"))
