from __future__ import annotations

import os

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models

from ..celery_app import celery_app
from ..deps import get_current_user, get_db, require_roles
from ..diagnostics import build_diagnostics
from ..runtime_overrides import clear_runtime_env_override, set_runtime_env_override
from ..pc_control_fallback import reset_pc_control_fallback_state

router = APIRouter(tags=["diagnostics"])


@router.get("/diagnostics")
def diagnostics(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return build_diagnostics(session, user)


@router.post("/diagnostics/adaptive-policy/apply")
def apply_adaptive_policy_recommendation(
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    report = build_diagnostics(session, user)
    readiness = report.get("autonomy_operational_readiness") or {}
    tuning = readiness.get("adaptive_tuning") or {}
    recommended_env = tuning.get("recommended_env") or {}
    if not isinstance(recommended_env, dict):
        recommended_env = {}
    applied_env: dict[str, str] = {}
    for key, value in recommended_env.items():
        key_norm = str(key or "").strip()
        if not key_norm.startswith("JARVIS_ADAPTIVE_POLICY_"):
            continue
        value_norm = str(value or "").strip()
        set_runtime_env_override(session, key_norm, value_norm)
        applied_env[key_norm] = value_norm
    return {
        "status": "applied" if applied_env else "noop",
        "target_profile": tuning.get("target_profile"),
        "applied_env": applied_env,
    }


@router.post("/diagnostics/adaptive-policy/reset")
def reset_adaptive_policy_recommendation(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    keys = (
        "JARVIS_ADAPTIVE_POLICY_ENABLED",
        "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD",
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_TOTAL",
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SUCCESS",
        "JARVIS_ADAPTIVE_POLICY_RELAX_MAX_FAILURE",
        "JARVIS_ADAPTIVE_POLICY_RELAX_MIN_SCORE",
    )
    removed = 0
    for key in keys:
        if clear_runtime_env_override(session, key):
            removed += 1
    return {"status": "reset", "removed": removed}


@router.post("/diagnostics/adaptive-policy/review-now")
def run_adaptive_policy_review_now(
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    if os.getenv("JARVIS_DISABLE_CELERY", "false").strip().lower() == "true":
        return {"status": "disabled", "task": "worker.adaptive_policy_auto_review"}
    celery_app.send_task("worker.adaptive_policy_auto_review")
    return {"status": "queued", "task": "worker.adaptive_policy_auto_review"}


@router.post("/diagnostics/pc-control/fallback/reset")
def reset_pc_control_fallback(
    session: Session = Depends(get_db),
    user: models.User = Depends(require_roles(models.UserRole.OWNER)),
):
    result = reset_pc_control_fallback_state(session, user.id)
    return result
