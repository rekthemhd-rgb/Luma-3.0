from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import (
    WorldFileIndexRequest,
    WorldEmailIndexRequest,
    WorldImageIndexRequest,
    WorldIndexStatusRead,
    WorldQueryRequest,
    WorldQueryResponse,
    WorldFeedbackRequest,
    EmailHistoryRead,
    ResolveFeedbackRequest,
    ResolveQueryRequest,
    ResolveQueryResponse,
    WorldIndexJobRead,
    WorldStateSnapshotRead,
    WorldStateConfigRead,
    WorldStateConfigUpdate,
)
from libs.core import context_fusion
from libs.core.world import file_indexer, email_history, image_indexer, graph, retrieval, resolver
from libs.core.world.aggregator import WorldStateAggregator, DEFAULT_REFRESH_INTERVALS

from ..deps import get_current_user, get_db, get_device_token_optional
from ..event_bus import event_bus
from .hud import create_hud_card
from ..world_jobs import create_world_index_job, enqueue_world_index_job

router = APIRouter(prefix="/world", tags=["world"])


def _serialize_snapshot(row: models.WorldStateSnapshot) -> WorldStateSnapshotRead:
    return WorldStateSnapshotRead(
        id=row.id,
        user_id=row.user_id,
        ts=row.ts,
        location=row.location_json,
        mobility_mode=row.mobility_mode,
        next_events=row.next_events_json or [],
        active_tasks=row.active_tasks_json or [],
        open_incidents=row.open_incidents_json or [],
        home_state_summary=row.home_state_summary_json,
        comms_summary=row.comms_summary_json,
        market_summary=row.market_summary_json,
        derived_risks=row.derived_risks_json or [],
    )


def _serialize_config(row: models.WorldStateConfig) -> WorldStateConfigRead:
    return WorldStateConfigRead(
        id=row.id,
        user_id=row.user_id,
        refresh_intervals=row.refresh_intervals_json or {},
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _get_or_create_world_config(session: Session, user_id: int) -> models.WorldStateConfig:
    config = (
        session.query(models.WorldStateConfig)
        .filter(models.WorldStateConfig.user_id == user_id)
        .first()
    )
    if config:
        return config
    now = datetime.utcnow()
    config = models.WorldStateConfig(
        user_id=user_id,
        refresh_intervals_json=dict(DEFAULT_REFRESH_INTERVALS),
        created_at=now,
        updated_at=now,
    )
    session.add(config)
    session.flush()
    return config


def _write_world_output(query_text: str, result: dict) -> None:
    output_root = os.getenv("WORLD_OUTPUT_PATH", "/data/cloud/output")
    try:
        root = Path(output_root)
        root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        filename = f"world_query_{stamp}.json"
        payload = {
            "ts_utc": datetime.utcnow().isoformat() + "Z",
            "query": query_text,
            "result": result,
        }
        (root / filename).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        return


@router.post("/index/files")
def index_files(
    payload: WorldFileIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = models.WorldIndexRun(
        user_id=user.id,
        index_type="files",
        status="running",
        started_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()
    stats = file_indexer.index_files(session, user, payload.roots, enable_ocr=payload.enable_ocr)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    run.stats_json = {
        "scanned": stats.scanned,
        "indexed_new": stats.indexed_new,
        "reindexed": stats.reindexed,
        "skipped": stats.skipped,
        "errors": stats.errors,
    }
    session.add(run)
    return {"status": "ok", "stats": run.stats_json}


@router.post("/index/email")
def index_email(
    payload: WorldEmailIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = models.WorldIndexRun(
        user_id=user.id,
        index_type="email",
        status="running",
        started_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()
    stats = email_history.index_email_history(session, user, limit=payload.limit)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    run.stats_json = {
        "fetched": stats.fetched,
        "inserted": stats.inserted,
        "skipped": stats.skipped,
    }
    session.add(run)
    return {"status": "ok", "stats": run.stats_json}


@router.post("/index/images")
def index_images(
    payload: WorldImageIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = models.WorldIndexRun(
        user_id=user.id,
        index_type="images",
        status="running",
        started_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()
    stats = image_indexer.index_images(session, user, payload.roots)
    run.status = "completed"
    run.finished_at = datetime.utcnow()
    run.stats_json = {
        "scanned": stats.scanned,
        "indexed_new": stats.indexed_new,
        "faces_assigned": stats.face_assigned,
    }
    session.add(run)
    return {"status": "ok", "stats": run.stats_json}


@router.get("/state/latest", response_model=WorldStateSnapshotRead)
def world_state_latest(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    latest = (
        session.query(models.WorldStateSnapshot)
        .filter(models.WorldStateSnapshot.user_id == user.id)
        .order_by(models.WorldStateSnapshot.ts.desc())
        .first()
    )
    if latest is None:
        latest = WorldStateAggregator().create_snapshot(session, user)
    return _serialize_snapshot(latest)


@router.get("/state/history", response_model=list[WorldStateSnapshotRead])
def world_state_history(
    from_: datetime = Query(..., alias="from"),
    to: datetime = Query(...),
    limit: int = Query(100, ge=1, le=500),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.WorldStateSnapshot)
        .filter(
            models.WorldStateSnapshot.user_id == user.id,
            models.WorldStateSnapshot.ts >= from_,
            models.WorldStateSnapshot.ts <= to,
        )
        .order_by(models.WorldStateSnapshot.ts.desc())
        .limit(limit)
        .all()
    )
    return [_serialize_snapshot(row) for row in rows]


@router.get("/config", response_model=WorldStateConfigRead)
def get_world_config(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return _serialize_config(_get_or_create_world_config(session, user.id))


@router.patch("/config", response_model=WorldStateConfigRead)
def patch_world_config(
    payload: WorldStateConfigUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    config = _get_or_create_world_config(session, user.id)
    merged = dict(config.refresh_intervals_json or {})
    merged.update(payload.refresh_intervals or {})
    config.refresh_intervals_json = merged
    config.updated_at = datetime.utcnow()
    session.add(config)
    session.flush()
    return _serialize_config(config)


@router.get("/index/status", response_model=list[WorldIndexStatusRead])
def index_status(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.WorldIndexRun)
        .filter(models.WorldIndexRun.user_id == user.id)
        .order_by(models.WorldIndexRun.started_at.desc())
        .limit(10)
        .all()
    )
    return [
        WorldIndexStatusRead(
            index_type=row.index_type,
            status=row.status,
            started_at=row.started_at,
            finished_at=row.finished_at,
            stats=row.stats_json,
        )
        for row in rows
    ]


@router.get("/index/jobs", response_model=list[WorldIndexJobRead])
def list_index_jobs(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = (
        session.query(models.WorldIndexRun)
        .filter(models.WorldIndexRun.user_id == user.id)
        .order_by(models.WorldIndexRun.started_at.desc())
        .limit(50)
        .all()
    )
    return [_to_job_read(row) for row in rows]


@router.get("/index/jobs/{job_id}", response_model=WorldIndexJobRead)
def get_index_job(
    job_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    row = (
        session.query(models.WorldIndexRun)
        .filter(models.WorldIndexRun.user_id == user.id, models.WorldIndexRun.id == job_id)
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Job not found")
    return _to_job_read(row)


@router.get("/email/search", response_model=list[EmailHistoryRead])
def email_search(
    q: str = Query(...),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    rows = email_history.search_email_history(session, user, q, limit=20)
    return [
        EmailHistoryRead(
            message_id=row.message_id,
            thread_id=row.thread_id,
            subject=row.subject,
            from_email=row.from_email,
            to=row.to_json,
            received_at=row.received_at,
            summary=row.summary,
            entities=row.entities_json,
        )
        for row in rows
    ]


@router.get("/person/{name}")
def person_lookup(
    name: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    label = (
        session.query(models.PersonLabel)
        .filter(models.PersonLabel.user_id == user.id, models.PersonLabel.display_name.ilike(f"%{name}%"))
        .first()
    )
    if not label:
        raise HTTPException(status_code=404, detail="Person not found")
    faces = (
        session.query(models.FaceInstance, models.FileAsset)
        .join(models.FileAsset, models.FileAsset.id == models.FaceInstance.asset_id)
        .filter(models.FaceInstance.person_label_id == label.id)
        .all()
    )
    return {
        "person": label.display_name,
        "assets": [
            {"asset_id": asset.id, "path": asset.original_path, "face_id": face.face_id}
            for face, asset in faces
        ],
    }


@router.get("/graph/entity/{name}")
def graph_entity(
    name: str,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return graph.get_entity_graph(session, user, name)


@router.post("/query", response_model=WorldQueryResponse)
def world_query(
    payload: WorldQueryRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    result = retrieval.query_world(session, user, payload.query, limit=payload.limit)
    log = models.WorldQueryLog(
        user_id=user.id,
        query_text=payload.query,
        results_json=result,
        created_at=datetime.utcnow(),
    )
    session.add(log)
    session.flush()
    _write_world_output(payload.query, result)
    return WorldQueryResponse(
        files=result["files"],
        emails=result["emails"],
        people=result["people"],
        summary=result["summary"],
        query_log_id=log.id,
    )


@router.post("/feedback")
def world_feedback(
    payload: WorldFeedbackRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    session.add(
        models.WorldFeedback(
            user_id=user.id,
            query_log_id=payload.query_log_id,
            selected_type=payload.selected_type,
            selected_id=payload.selected_id,
            feedback=payload.feedback,
            created_at=datetime.utcnow(),
        )
    )
    stat = (
        session.query(models.WorldEntityStat)
        .filter(
            models.WorldEntityStat.user_id == user.id,
            models.WorldEntityStat.entity_type == payload.selected_type,
            models.WorldEntityStat.entity_id == payload.selected_id,
        )
        .first()
    )
    delta = 1.0 if payload.feedback == "positive" else -1.0
    if stat:
        stat.score += delta
        stat.updated_at = datetime.utcnow()
        session.add(stat)
    else:
        session.add(
            models.WorldEntityStat(
                user_id=user.id,
                entity_type=payload.selected_type,
                entity_id=payload.selected_id,
                score=delta,
                updated_at=datetime.utcnow(),
            )
        )
    return {"status": "ok"}


@router.post("/resolve_query", response_model=ResolveQueryResponse)
def resolve_query(
    payload: ResolveQueryRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    device_token: models.DeviceToken | None = Depends(get_device_token_optional),
):
    result = resolver.resolve_query(session, user, payload.query)
    context = context_fusion.load_session_context(session, user.id, payload.model_dump(exclude_none=True))
    if result.get("needs_disambiguation"):
        pending_spec = {
            "id": f"resolve:{datetime.utcnow().timestamp()}",
            "domain": "world",
            "action": "query",
            "args": {
                "query": payload.query,
                "options": [option.get("ref") for option in (result.get("options") or [])[:5]],
            },
        }
        context_fusion.mark_pending_followup(session, user.id, payload.model_dump(exclude_none=True), context, pending_spec)
    else:
        context_fusion.clear_pending_followup(session, user.id, payload.model_dump(exclude_none=True), context)
    result_card = {
        "title": "Resolver Results",
        "subtitle": payload.query,
        "body": result.get("answer") or "",
        "buttons": [
            {"label": option.get("label"), "action_ref": f"/world/resolve_feedback?ref={option.get('ref')}"}
            for option in (result.get("options") or [])[:3]
        ],
    }
    can_render = True
    if device_token and device_token.device:
        state = device_token.device.state or {}
        caps = state.get("delivery_capabilities")
        if isinstance(caps, dict):
            can_render = bool(caps.get("can_render_hud_cards", True))
    if can_render:
        create_hud_card(
            session,
            user.id,
            "result_card",
            {
                **result_card,
                "pinned": True,
                "ttl_ms": 120000,
                "type": "result_card",
            },
            priority=75,
        )
    event_bus.publish("result_card", {"user_id": user.id, "result_card": result_card, "query": payload.query})
    return ResolveQueryResponse(
        answer=result.get("answer") or "",
        hits=[
            {
                "type": str(hit.get("type") or ""),
                "id": str(hit.get("id") or ""),
                "title": str(hit.get("title") or ""),
                "score": float(hit.get("score") or 0.0),
                "why": str(hit.get("why") or ""),
            }
            for hit in (result.get("hits") or [])
        ],
        needs_disambiguation=bool(result.get("needs_disambiguation")),
        options=[
            {"label": str(opt.get("label") or ""), "ref": str(opt.get("ref") or "")}
            for opt in (result.get("options") or [])
        ],
    )


@router.post("/resolve_feedback")
def resolve_feedback(
    payload: ResolveFeedbackRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    resolver.record_feedback(session, user, payload.query, payload.chosen_ref)
    return {"status": "ok"}


@router.post("/index/jobs/files")
def start_file_index_job(
    payload: WorldFileIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = create_world_index_job(
        session,
        user.id,
        "files",
        {"roots": payload.roots, "enable_ocr": payload.enable_ocr},
    )
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


@router.post("/index/jobs/email")
def start_email_index_job(
    payload: WorldEmailIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = create_world_index_job(session, user.id, "email", {"max_messages": payload.limit})
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


@router.post("/index/jobs/images")
def start_image_index_job(
    payload: WorldImageIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = create_world_index_job(session, user.id, "images", {"roots": payload.roots})
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


def _to_job_read(row: models.WorldIndexRun) -> WorldIndexJobRead:
    stats = row.stats_json or {}
    progress = stats.get("progress_json") if isinstance(stats, dict) else {}
    error = stats.get("error") if isinstance(stats, dict) else None
    return WorldIndexJobRead(
        id=row.id,
        type=row.index_type,
        status=row.status,
        started_at=row.started_at,
        finished_at=row.finished_at,
        progress_json=progress or {},
        error=str(error) if error else None,
    )
