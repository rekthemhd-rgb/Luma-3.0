from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models

TEMP_BUFFER_TTL_HOURS = 2


def get_or_create_policy(session: Session, user_id: int) -> models.PrivacyPolicy:
    policy = (
        session.query(models.PrivacyPolicy)
        .filter(models.PrivacyPolicy.user_id == user_id)
        .first()
    )
    if policy:
        return policy
    policy = models.PrivacyPolicy(
        user_id=user_id,
        store_audio_default=False,
        store_transcript_default=True,
        retention_days_transcripts=30,
        retention_days_summaries=365,
        retention_days_vision_observations=7,
        retention_days_vision_snapshots=30,
        auto_purge_enabled=True,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(policy)
    session.flush()
    return policy


def purge_expired_conversation_data(
    session: Session,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, int]:
    now = now or datetime.utcnow()
    deleted_segments = 0
    deleted_summaries = 0
    policies = []
    if user_id is not None:
        policies = [get_or_create_policy(session, user_id)]
    else:
        users = session.query(models.User).all()
        policies = [get_or_create_policy(session, user.id) for user in users]

    for policy in policies:
        if not policy.auto_purge_enabled and not force:
            continue
        transcript_cutoff = now - timedelta(days=policy.retention_days_transcripts)
        summary_cutoff = now - timedelta(days=policy.retention_days_summaries)
        temp_cutoff = now - timedelta(hours=TEMP_BUFFER_TTL_HOURS)

        transcript_sessions = (
            select(models.ConversationSession.id)
            .where(
                models.ConversationSession.user_id == policy.user_id,
                models.ConversationSession.started_at <= transcript_cutoff,
            )
            .subquery()
        )
        summary_sessions = (
            select(models.ConversationSession.id)
            .where(
                models.ConversationSession.user_id == policy.user_id,
                models.ConversationSession.started_at <= summary_cutoff,
            )
            .subquery()
        )
        temp_sessions = (
            select(models.ConversationSession.id)
            .where(
                models.ConversationSession.user_id == policy.user_id,
                models.ConversationSession.ended_at.isnot(None),
                models.ConversationSession.ended_at <= temp_cutoff,
                models.ConversationSession.status != models.ConversationStatus.SAVE,
            )
            .subquery()
        )

        deleted_segments += (
            session.query(models.TranscriptSegment)
            .filter(models.TranscriptSegment.session_id.in_(transcript_sessions))
            .delete(synchronize_session=False)
        )
        deleted_summaries += (
            session.query(models.ConversationSummary)
            .filter(models.ConversationSummary.session_id.in_(summary_sessions))
            .delete(synchronize_session=False)
        )
        deleted_segments += (
            session.query(models.TranscriptSegment)
            .filter(models.TranscriptSegment.session_id.in_(temp_sessions))
            .delete(synchronize_session=False)
        )
        deleted_summaries += (
            session.query(models.ConversationSummary)
            .filter(models.ConversationSummary.session_id.in_(temp_sessions))
            .delete(synchronize_session=False)
        )

    return {
        "deleted_transcript_segments": deleted_segments,
        "deleted_summaries": deleted_summaries,
    }


def purge_expired_vision_data(
    session: Session,
    *,
    user_id: int | None = None,
    now: datetime | None = None,
    force: bool = False,
) -> dict[str, int]:
    now = now or datetime.utcnow()
    deleted_observations = 0
    deleted_snapshots = 0
    policies = []
    if user_id is not None:
        policies = [get_or_create_policy(session, user_id)]
    else:
        users = session.query(models.User).all()
        policies = [get_or_create_policy(session, user.id) for user in users]

    for policy in policies:
        if not policy.auto_purge_enabled and not force:
            continue
        observation_cutoff = now - timedelta(days=policy.retention_days_vision_observations)
        snapshot_cutoff = now - timedelta(days=policy.retention_days_vision_snapshots)

        session_ids = (
            select(models.VisionSession.id)
            .where(models.VisionSession.user_id == policy.user_id)
            .subquery()
        )

        deleted_observations += (
            session.query(models.VisionObservation)
            .filter(
                models.VisionObservation.session_id.in_(session_ids),
                models.VisionObservation.ts <= observation_cutoff,
            )
            .delete(synchronize_session=False)
        )

        snapshots = (
            session.query(models.VisionSnapshot)
            .filter(
                models.VisionSnapshot.user_id == policy.user_id,
                models.VisionSnapshot.ts <= snapshot_cutoff,
            )
            .all()
        )
        from . import vision_storage

        for snapshot in snapshots:
            vision_storage.delete_snapshot(snapshot.image_path)
        if snapshots:
            snapshot_ids = [snapshot.id for snapshot in snapshots]
            deleted_snapshots += (
                session.query(models.VisionSnapshot)
                .filter(models.VisionSnapshot.id.in_(snapshot_ids))
                .delete(synchronize_session=False)
            )

    return {
        "deleted_vision_observations": deleted_observations,
        "deleted_vision_snapshots": deleted_snapshots,
    }
