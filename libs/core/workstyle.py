from __future__ import annotations

from datetime import datetime

from . import models


def get_or_create_work_style(session, user_id: int) -> models.WorkStyleProfile:
    profile = (
        session.query(models.WorkStyleProfile)
        .filter(models.WorkStyleProfile.user_id == user_id)
        .first()
    )
    if profile:
        return profile
    profile = models.WorkStyleProfile(
        user_id=user_id,
        preferred_response_speed="normal",
        meeting_density_preference="balanced",
        deep_work_blocks=False,
        deep_work_block_length=None,
        decision_style="balanced",
        language_preference_json=None,
        interruption_tolerance="medium",
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(profile)
    session.flush()
    return profile


def apply_updates(profile: models.WorkStyleProfile, updates: dict) -> models.WorkStyleProfile:
    for key, value in updates.items():
        setattr(profile, key, value)
    profile.updated_at = datetime.utcnow()
    return profile


def to_constraints(profile: models.WorkStyleProfile) -> dict:
    return {
        "preferred_response_speed": profile.preferred_response_speed,
        "meeting_density_preference": profile.meeting_density_preference,
        "deep_work_blocks": profile.deep_work_blocks,
        "deep_work_block_length": profile.deep_work_block_length,
        "decision_style": profile.decision_style,
        "language_preference_json": profile.language_preference_json,
        "interruption_tolerance": profile.interruption_tolerance,
    }
