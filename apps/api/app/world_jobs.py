from __future__ import annotations

import os
from datetime import datetime

from sqlalchemy.orm import Session

from libs.core import models
from libs.core.database import get_session
from libs.core.world import email_history, file_indexer, image_indexer

from .celery_app import celery_app


def create_world_index_job(
    session: Session,
    user_id: int,
    index_type: str,
    payload: dict | None = None,
) -> models.WorldIndexRun:
    run = models.WorldIndexRun(
        user_id=user_id,
        index_type=index_type,
        status="queued",
        started_at=datetime.utcnow(),
        stats_json={
            "type": index_type,
            "progress_json": {"state": "queued", "percent": 0},
            "payload": payload or {},
            "error": None,
        },
    )
    session.add(run)
    session.flush()
    return run


def enqueue_world_index_job(run: models.WorldIndexRun) -> None:
    if os.getenv("JARVIS_DISABLE_CELERY", "false").lower() == "true":
        _run_world_index_job_inline(run.id)
        return
    celery_app.send_task("worker.run_world_index_job", args=[run.id])


def _run_world_index_job_inline(run_id: int) -> None:
    with get_session() as session:
        run = session.get(models.WorldIndexRun, run_id)
        if not run:
            return
        user = session.get(models.User, run.user_id)
        if not user:
            run.status = "failed"
            run.finished_at = datetime.utcnow()
            run.stats_json = {"error": "missing_user", "progress_json": {"state": "failed", "percent": 100}}
            session.add(run)
            return
        payload = (run.stats_json or {}).get("payload") if isinstance(run.stats_json, dict) else {}
        payload = payload or {}
        run.status = "running"
        run.stats_json = {"payload": payload, "progress_json": {"state": "running", "percent": 30}}
        session.add(run)
        session.flush()
        try:
            if run.index_type == "files":
                stats = file_indexer.index_files(
                    session,
                    user,
                    payload.get("roots") or [],
                    enable_ocr=bool(payload.get("enable_ocr", False)),
                )
                out = {
                    "scanned": stats.scanned,
                    "indexed_new": stats.indexed_new,
                    "reindexed": stats.reindexed,
                    "skipped": stats.skipped,
                    "errors": stats.errors,
                }
            elif run.index_type == "email":
                stats = email_history.index_email_history(session, user, limit=int(payload.get("max_messages") or 200))
                out = {"fetched": stats.fetched, "inserted": stats.inserted, "skipped": stats.skipped}
            elif run.index_type == "images":
                stats = image_indexer.index_images(session, user, payload.get("roots") or [])
                out = {"scanned": stats.scanned, "indexed_new": stats.indexed_new, "faces_assigned": stats.face_assigned}
            else:
                raise ValueError(f"unsupported_index_type:{run.index_type}")
            run.status = "completed"
            run.finished_at = datetime.utcnow()
            run.stats_json = {
                "payload": payload,
                "stats": out,
                "error": None,
                "progress_json": {"state": "completed", "percent": 100, "stats": out},
            }
            session.add(run)
        except Exception as exc:  # noqa: BLE001
            run.status = "failed"
            run.finished_at = datetime.utcnow()
            run.stats_json = {
                "payload": payload,
                "error": str(exc),
                "progress_json": {"state": "failed", "percent": 100},
            }
            session.add(run)
