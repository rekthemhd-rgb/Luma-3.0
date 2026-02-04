from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models, privacy
from libs.core.schemas import PrivacyPolicyRead, PrivacyPolicyUpdate, PrivacyPurgeResponse

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/privacy", tags=["privacy"])


def _policy_to_read(policy: models.PrivacyPolicy) -> PrivacyPolicyRead:
    return PrivacyPolicyRead(
        store_audio_default=policy.store_audio_default,
        store_transcript_default=policy.store_transcript_default,
        retention_days_transcripts=policy.retention_days_transcripts,
        retention_days_summaries=policy.retention_days_summaries,
        retention_days_vision_observations=policy.retention_days_vision_observations,
        retention_days_vision_snapshots=policy.retention_days_vision_snapshots,
        auto_purge_enabled=policy.auto_purge_enabled,
    )


@router.get("/policy", response_model=PrivacyPolicyRead)
def get_policy(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = privacy.get_or_create_policy(session, user.id)
    return _policy_to_read(policy)


@router.patch("/policy", response_model=PrivacyPolicyRead)
def update_policy(
    payload: PrivacyPolicyUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    policy = privacy.get_or_create_policy(session, user.id)
    data = payload.model_dump(exclude_unset=True)
    for key, value in data.items():
        setattr(policy, key, value)
    policy.updated_at = datetime.utcnow()
    session.add(policy)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"privacy_policy_update:{sorted(data.keys())}",
            path="/privacy/policy",
            method="PATCH",
        )
    )
    return _policy_to_read(policy)


@router.post("/purge_now", response_model=PrivacyPurgeResponse)
def purge_now(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    result = privacy.purge_expired_conversation_data(session, user_id=user.id, force=True)
    vision_result = privacy.purge_expired_vision_data(session, user_id=user.id, force=True)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=(
                "privacy_purge_now:"
                f"segments:{result['deleted_transcript_segments']}:"
                f"summaries:{result['deleted_summaries']}:"
                f"vision_obs:{vision_result['deleted_vision_observations']}:"
                f"vision_snaps:{vision_result['deleted_vision_snapshots']}"
            ),
            path="/privacy/purge_now",
            method="POST",
        )
    )
    return PrivacyPurgeResponse(**result, **vision_result)
