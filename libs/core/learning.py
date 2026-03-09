from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from . import models

BREVITY_THRESHOLD = 0.85
FORMAL_WORDS = ("sehr geehrte", "mit freundlichen", "freundliche grüße", "sincerely", "best regards", "following up")
CASUAL_WORDS = ("hi", "hallo", "hey", "cheers")


def record_preference_adjustment(
    session,
    user_id: int,
    what_changed: str,
    before: str,
    after: str,
    threshold: int = 3,
) -> tuple[models.PreferenceAdjustment, bool]:
    adjustment = (
        session.query(models.PreferenceAdjustment)
        .filter(
            models.PreferenceAdjustment.user_id == user_id,
            models.PreferenceAdjustment.what_changed == what_changed,
            models.PreferenceAdjustment.before == before,
            models.PreferenceAdjustment.after == after,
        )
        .first()
    )
    if adjustment:
        adjustment.frequency += 1
        adjustment.updated_at = datetime.utcnow()
        session.add(adjustment)
    else:
        adjustment = models.PreferenceAdjustment(
            user_id=user_id,
            what_changed=what_changed,
            before=before,
            after=after,
            frequency=1,
            status=models.PreferenceAdjustmentStatus.PENDING,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        session.add(adjustment)
        session.flush()

    return adjustment, adjustment.frequency >= threshold


def ensure_behavior_model(session, user_id: int) -> models.UserBehaviorModel:
    model = (
        session.query(models.UserBehaviorModel)
        .filter(models.UserBehaviorModel.user_id == user_id)
        .first()
    )
    if model:
        return model
    model = models.UserBehaviorModel(
        user_id=user_id,
        writing_style_json={},
        scheduling_preferences_json={},
        response_time_norms_json={},
        common_corrections_json={},
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(model)
    session.flush()
    return model


def reset_behavior_model(session, user_id: int) -> models.UserBehaviorModel:
    model = ensure_behavior_model(session, user_id)
    model.writing_style_json = {}
    model.scheduling_preferences_json = {}
    model.response_time_norms_json = {}
    model.common_corrections_json = {}
    model.updated_at = datetime.utcnow()
    session.add(model)
    return model


def record_draft_diff(
    session,
    user_id: int,
    source: str,
    before_text: str,
    after_text: str,
    change_tags: list[str] | None = None,
    draft_id: int | None = None,
) -> tuple[models.DraftDiff, list[str]]:
    tags = change_tags or _infer_change_tags(before_text, after_text)
    diff = models.DraftDiff(
        user_id=user_id,
        source=source,
        draft_id=draft_id,
        before_text=before_text,
        after_text=after_text,
        change_tags_json=tags,
        created_at=datetime.utcnow(),
    )
    session.add(diff)
    session.flush()
    _update_behavior_from_tags(session, user_id, tags)
    return diff, tags


def record_approval_feedback(session, user_id: int, action_type: str, outcome: str) -> None:
    model = ensure_behavior_model(session, user_id)
    response_norms = model.response_time_norms_json or {}
    bucket = response_norms.get(action_type, {"approved": 0, "rejected": 0, "last_feedback_at": None})
    if outcome not in {"approved", "rejected"}:
        outcome = "approved"
    bucket[outcome] = int(bucket.get(outcome, 0)) + 1
    bucket["last_feedback_at"] = datetime.utcnow().isoformat() + "Z"
    response_norms[action_type] = bucket
    model.response_time_norms_json = response_norms
    model.updated_at = datetime.utcnow()
    session.add(model)


def propose_profile_update(
    session,
    user_id: int,
    tags: Iterable[str],
    threshold: int = 3,
) -> list[models.PreferenceAdjustment]:
    adjustments: list[models.PreferenceAdjustment] = []
    for tag in tags:
        if tag not in {"more_brief", "more_formal", "less_formal"}:
            continue
        if tag == "more_brief":
            what_changed = "tone_profile_brevity"
            before = "brevity"
            after = "increase"
        elif tag == "more_formal":
            what_changed = "tone_profile_formality"
            before = "formality"
            after = "increase"
        else:
            what_changed = "tone_profile_formality"
            before = "formality"
            after = "decrease"
        adjustment, should_propose = record_preference_adjustment(
            session,
            user_id,
            what_changed=what_changed,
            before=before,
            after=after,
            threshold=threshold,
        )
        adjustments.append(adjustment)
        if should_propose:
            _create_profile_approval(session, user_id, tag)
    return adjustments


def _infer_change_tags(before_text: str, after_text: str) -> list[str]:
    tags: list[str] = []
    before_len = max(1, len(before_text))
    after_len = len(after_text)
    ratio = after_len / before_len
    if ratio < BREVITY_THRESHOLD:
        tags.append("more_brief")
    if ratio > 1.15:
        tags.append("more_detailed")
    before_lower = before_text.lower()
    after_lower = after_text.lower()
    if _has_greeting(after_text) and not _has_greeting(before_text):
        tags.append("add_greeting")
    if _has_closing(after_text) and not _has_closing(before_text):
        tags.append("add_closing")
    if any(word in after_lower for word in FORMAL_WORDS) and not any(word in before_lower for word in FORMAL_WORDS):
        tags.append("more_formal")
    if any(word in after_lower for word in CASUAL_WORDS) and not any(word in before_lower for word in CASUAL_WORDS):
        tags.append("less_formal")
    return tags


def _update_behavior_from_tags(session, user_id: int, tags: Iterable[str]) -> None:
    model = ensure_behavior_model(session, user_id)
    style = model.writing_style_json or {}
    corrections = model.common_corrections_json or {}
    total = int(style.get("edit_count", 0)) + 1
    style["edit_count"] = total
    for tag in tags:
        corrections[tag] = int(corrections.get(tag, 0)) + 1
        style[tag] = int(style.get(tag, 0)) + 1
    model.writing_style_json = style
    model.common_corrections_json = corrections
    model.updated_at = datetime.utcnow()
    session.add(model)


def _create_profile_approval(session, user_id: int, tag: str) -> None:
    pending = (
        session.query(models.ApprovalRequest)
        .filter(
            models.ApprovalRequest.user_id == user_id,
            models.ApprovalRequest.action_type == "update_tone_profile",
            models.ApprovalRequest.status == models.ApprovalStatus.PENDING,
        )
        .first()
    )
    if pending:
        return
    if tag == "more_brief":
        change = {"brevity_delta": 10}
        summary = "Update tone profile to be more concise."
    elif tag == "more_formal":
        change = {"formality_delta": 10}
        summary = "Update tone profile to be more formal."
    else:
        change = {"formality_delta": -10}
        summary = "Update tone profile to be less formal."
    request = models.ApprovalRequest(
        user_id=user_id,
        task_id=None,
        step_index=None,
        action_type="update_tone_profile",
        action_payload_json=change,
        summary_md=summary,
        status=models.ApprovalStatus.PENDING,
        expires_at=datetime.utcnow() + timedelta(hours=6),
    )
    session.add(request)


def _has_greeting(text: str) -> bool:
    lowered = text.strip().lower()
    return lowered.startswith(("hello", "hi", "hallo", "guten tag", "sehr geehrte"))


def _has_closing(text: str) -> bool:
    lowered = text.lower()
    return any(phrase in lowered for phrase in ("best regards", "kind regards", "viele grüße", "mit freundlichen"))

