from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import WorldStateConfigRead, WorldStateConfigUpdate, WorldStateSnapshotRead
from libs.core.world import WorldStateAggregator

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/world", tags=["world"])


def get_world_aggregator() -> WorldStateAggregator:
    return WorldStateAggregator()


def _snapshot_to_read(snapshot: models.WorldStateSnapshot) -> WorldStateSnapshotRead:
    return WorldStateSnapshotRead(
        id=snapshot.id,
        user_id=snapshot.user_id,
        ts=snapshot.ts,
        location=snapshot.location_json,
        mobility_mode=snapshot.mobility_mode,
        next_events=snapshot.next_events_json or [],
        active_tasks=snapshot.active_tasks_json or [],
        open_incidents=snapshot.open_incidents_json or [],
        home_state_summary=snapshot.home_state_summary_json,
        comms_summary=snapshot.comms_summary_json,
        market_summary=snapshot.market_summary_json,
        derived_risks=snapshot.derived_risks_json or [],
    )


def _config_to_read(config: models.WorldStateConfig) -> WorldStateConfigRead:
    return WorldStateConfigRead(
        id=config.id,
        user_id=config.user_id,
        refresh_intervals=config.refresh_intervals_json or {},
        created_at=config.created_at,
        updated_at=config.updated_at,
    )


@router.get("/state/latest", response_model=WorldStateSnapshotRead)
def latest_state(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    aggregator: WorldStateAggregator = Depends(get_world_aggregator),
):
    snapshot = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    if not snapshot:
        snapshot = aggregator.create_snapshot(session, user)
    return _snapshot_to_read(snapshot)


@router.get("/state/history", response_model=list[WorldStateSnapshotRead])
def state_history(
    time_from: datetime | None = Query(default=None, alias="from"),
    time_to: datetime | None = Query(default=None, alias="to"),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    query = session.query(models.WorldStateSnapshot).filter(models.WorldStateSnapshot.user_id == user.id)
    if time_from:
        query = query.filter(models.WorldStateSnapshot.ts >= time_from)
    if time_to:
        query = query.filter(models.WorldStateSnapshot.ts <= time_to)
    snapshots = query.order_by(models.WorldStateSnapshot.ts.desc()).limit(200).all()
    return [_snapshot_to_read(snapshot) for snapshot in snapshots]


@router.patch("/config", response_model=WorldStateConfigRead)
def update_config(
    payload: WorldStateConfigUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    config = (
        session.query(models.WorldStateConfig)
        .filter(models.WorldStateConfig.user_id == user.id)
        .first()
    )
    now = datetime.utcnow()
    if not config:
        if not payload.refresh_intervals:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="World state config not found",
            )
        config = models.WorldStateConfig(
            user_id=user.id,
            refresh_intervals_json=payload.refresh_intervals,
            created_at=now,
            updated_at=now,
        )
        session.add(config)
        session.flush()
        return _config_to_read(config)

    if payload.refresh_intervals:
        config.refresh_intervals_json = payload.refresh_intervals
        config.updated_at = now
    return _config_to_read(config)
