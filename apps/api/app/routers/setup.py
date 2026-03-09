from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta
import json
from urllib.parse import urlencode

import httpx
import redis
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import device_tokens, models, privacy
from libs.core.schemas import (
    SetupCompleteRequest,
    SetupCompleteResponse,
    SetupDiagnosticsResponse,
    SetupStateRead,
    SetupStatusResponse,
    OnboardingEmailIndexRequest,
    OnboardingPreferencesRequest,
    OnboardingRootsRequest,
)
from libs.core.security import hash_password

from ..deps import _hash_device_token, get_current_user, get_db
from ..world_jobs import create_world_index_job, enqueue_world_index_job

router = APIRouter(prefix="/setup", tags=["setup"])

SETUP_STEPS = [
    "create_owner",
    "pair_device",
    "language_defaults",
    "privacy_policy",
    "diagnostics",
]

PAIRING_TTL_MINUTES = 15
ONBOARDING_FILES_KEY = "onboarding_files_roots"
ONBOARDING_IMAGES_KEY = "onboarding_images_roots"
ONBOARDING_PREFS_KEY = "onboarding_preferences"


def _get_owner(session: Session) -> models.User | None:
    return (
        session.query(models.User)
        .filter(models.User.role == models.UserRole.OWNER)
        .order_by(models.User.id.asc())
        .first()
    )


def _get_state(session: Session, step: str) -> models.SetupState | None:
    return session.query(models.SetupState).filter(models.SetupState.step == step).first()


def _set_state(
    session: Session,
    step: str,
    *,
    metadata: dict | None = None,
    completed_at: datetime | None = None,
) -> models.SetupState:
    state = _get_state(session, step)
    now = completed_at or datetime.utcnow()
    if state:
        state.completed_at = now
        state.metadata_json = metadata
        return state
    state = models.SetupState(
        step=step,
        completed_at=now,
        metadata_json=metadata,
        created_at=now,
    )
    session.add(state)
    return state


def _upsert_setting(session: Session, key: str, value: str) -> None:
    setting = session.query(models.Setting).filter(models.Setting.key == key).first()
    if setting:
        setting.value = value
        session.add(setting)
        return
    session.add(models.Setting(key=key, value=value))


def _get_json_setting(session: Session, key: str, default: dict | list) -> dict | list:
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if not row or not row.value:
        return default
    try:
        payload = json.loads(row.value)
    except json.JSONDecodeError:
        return default
    if isinstance(default, list) and isinstance(payload, list):
        return payload
    if isinstance(default, dict) and isinstance(payload, dict):
        return payload
    return default


def _upsert_json_setting(session: Session, key: str, payload: dict | list) -> None:
    compact = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    if len(compact) > 250:
        if isinstance(payload, dict):
            trimmed = {}
            for k, value in payload.items():
                if isinstance(value, str):
                    trimmed[k] = value[:64]
                elif isinstance(value, list):
                    trimmed[k] = [str(item)[:80] for item in value[:3]]
            compact = json.dumps(trimmed, separators=(",", ":"), ensure_ascii=True)
        elif isinstance(payload, list):
            compact = json.dumps([str(item)[:80] for item in payload[:3]], separators=(",", ":"), ensure_ascii=True)
    _upsert_setting(session, key, compact[:250])


def _state_to_read(state: models.SetupState | None, step: str) -> SetupStateRead:
    completed_at = state.completed_at if state else None
    metadata = state.metadata_json if state else None
    return SetupStateRead(
        step=step,
        completed_at=completed_at,
        metadata=metadata,
        completed=completed_at is not None,
    )


@router.get("/status", response_model=SetupStatusResponse)
def status_setup(session: Session = Depends(get_db)):
    states = {
        state.step: state
        for state in session.query(models.SetupState).all()
    }
    steps = [_state_to_read(states.get(step), step) for step in SETUP_STEPS]
    return SetupStatusResponse(steps=steps)


@router.post("/complete_step", response_model=SetupCompleteResponse)
def complete_step(
    payload: SetupCompleteRequest,
    session: Session = Depends(get_db),
):
    if payload.step not in SETUP_STEPS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unknown setup step")

    device_token = None
    pairing_token = None
    pairing_expires_at = None
    metadata = payload.metadata or {}

    if payload.step == "create_owner":
        if not payload.owner_email or not payload.owner_password:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Owner credentials required")
        owner = session.query(models.User).filter(models.User.email == payload.owner_email).first()
        if not owner:
            owner = models.User(
                email=payload.owner_email,
                hashed_password=hash_password(payload.owner_password),
                role=models.UserRole.OWNER,
            )
            session.add(owner)
            session.flush()
        metadata = {"owner_email": owner.email}

    if payload.step == "pair_device":
        owner = _get_owner(session)
        if not owner:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Owner must exist first")
        if not payload.device_name or not payload.device_type:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Device details required")
        scopes = payload.device_scopes or [
            "events:read",
            "hud:read",
            "voice:write",
            "location:write",
            "approvals:write",
        ]
        device = models.Device(
            user_id=owner.id,
            name=payload.device_name,
            device_type=payload.device_type,
        )
        session.add(device)
        session.flush()
        try:
            device_token, device_token_record = device_tokens.create_device_token(session, device.id, scopes)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JARVIS_MASTER_KEY required to encrypt device tokens",
            ) from exc
        pairing_token = secrets.token_urlsafe(20)
        pairing = models.DevicePairing(
            device_token_id=device_token_record.id,
            pairing_token_hash=_hash_device_token(pairing_token),
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=PAIRING_TTL_MINUTES),
        )
        session.add(pairing)
        pairing_expires_at = pairing.expires_at
        device_token = None
        metadata = {
            "device_id": device.id,
            "scopes": scopes,
            "pairing_expires_at": pairing.expires_at.isoformat(),
        }

    if payload.step == "language_defaults":
        language = payload.language or "en"
        _upsert_setting(session, "default_language", language)
        metadata = {"language": language}
        if payload.wakeword:
            _upsert_setting(session, "wakeword", payload.wakeword)
            metadata["wakeword"] = payload.wakeword

    if payload.step == "privacy_policy":
        owner = _get_owner(session)
        if not owner:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Owner must exist first")
        policy = privacy.get_or_create_policy(session, owner.id)
        if payload.store_audio_default is not None:
            policy.store_audio_default = payload.store_audio_default
        if payload.store_transcript_default is not None:
            policy.store_transcript_default = payload.store_transcript_default
        if payload.retention_days_transcripts is not None:
            policy.retention_days_transcripts = payload.retention_days_transcripts
        if payload.retention_days_summaries is not None:
            policy.retention_days_summaries = payload.retention_days_summaries
        if payload.retention_days_vision_observations is not None:
            policy.retention_days_vision_observations = payload.retention_days_vision_observations
        if payload.retention_days_vision_snapshots is not None:
            policy.retention_days_vision_snapshots = payload.retention_days_vision_snapshots
        policy.updated_at = datetime.utcnow()
        session.add(policy)
        metadata = {
            "store_audio_default": policy.store_audio_default,
            "store_transcript_default": policy.store_transcript_default,
            "retention_days_transcripts": policy.retention_days_transcripts,
            "retention_days_summaries": policy.retention_days_summaries,
            "retention_days_vision_observations": policy.retention_days_vision_observations,
            "retention_days_vision_snapshots": policy.retention_days_vision_snapshots,
        }

    if payload.step == "diagnostics":
        metadata = metadata or {"note": "Use /setup/run_diagnostics to run checks."}

    state = _set_state(session, payload.step, metadata=metadata)
    return SetupCompleteResponse(
        state=_state_to_read(state, payload.step),
        device_token=device_token,
        pairing_token=pairing_token,
        pairing_expires_at=pairing_expires_at,
    )


@router.post("/run_diagnostics", response_model=SetupDiagnosticsResponse)
def run_diagnostics(session: Session = Depends(get_db)):
    results: dict[str, dict] = {}
    ok = True

    try:
        session.query(models.User).limit(1).all()
        results["db"] = {"ok": True}
    except Exception as exc:
        results["db"] = {"ok": False, "error": str(exc)}
        ok = False

    redis_url = os.getenv("REDIS_URL") or os.getenv("CELERY_BROKER_URL") or "redis://redis:6379/0"
    try:
        client = redis.Redis.from_url(redis_url, decode_responses=True)
        client.ping()
        results["redis"] = {"ok": True}
    except Exception as exc:
        results["redis"] = {"ok": False, "error": str(exc)}
        ok = False

    def _check_http(name: str, url: str) -> None:
        nonlocal ok
        try:
            res = httpx.get(url, timeout=2.5)
            results[name] = {"ok": res.status_code == 200, "status_code": res.status_code}
            if res.status_code != 200:
                ok = False
        except Exception as exc:
            results[name] = {"ok": False, "error": str(exc)}
            ok = False

    _check_http("worker", os.getenv("WORKER_HEALTH_URL", "http://worker:9000/healthz"))

    state_metadata = {"ok": ok, "results": results}
    state = _set_state(session, "diagnostics", metadata=state_metadata, completed_at=datetime.utcnow())
    if not ok:
        state.completed_at = None
    return SetupDiagnosticsResponse(ok=ok, results=results)


@router.get("/onboarding")
def onboarding_status(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    files_roots = _get_json_setting(session, ONBOARDING_FILES_KEY, [])
    image_roots = _get_json_setting(session, ONBOARDING_IMAGES_KEY, [])
    prefs = _get_json_setting(session, ONBOARDING_PREFS_KEY, {})
    gmail_connected = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .count()
        > 0
    )
    return {
        "single_user": True,
        "steps": {
            "files": {"configured": bool(files_roots), "roots": files_roots},
            "email": {"connected": gmail_connected},
            "images": {"configured": bool(image_roots), "roots": image_roots},
            "preferences": {"configured": bool(prefs), "values": prefs},
        },
    }


@router.post("/onboarding/files")
def onboarding_files(
    payload: OnboardingRootsRequest,
    session: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    roots = [str(root).strip() for root in payload.roots if str(root).strip()]
    _upsert_json_setting(session, ONBOARDING_FILES_KEY, roots)
    _set_state(session, "onboarding_files", metadata={"roots": roots})
    return {"status": "ok", "roots": roots}


@router.post("/onboarding/files/run_index")
def onboarding_files_run_index(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    roots = _get_json_setting(session, ONBOARDING_FILES_KEY, [])
    run = create_world_index_job(
        session,
        user.id,
        "files",
        {"roots": roots, "enable_ocr": False},
    )
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


@router.post("/onboarding/email/connect")
def onboarding_email_connect(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    connected = (
        session.query(models.OAuthAccount)
        .filter(models.OAuthAccount.user_id == user.id, models.OAuthAccount.provider == "google")
        .count()
        > 0
    )
    if connected:
        return {"status": "connected"}
    client_id = os.getenv("GOOGLE_CLIENT_ID", "")
    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/connectors/google/callback")
    if not client_id:
        raise HTTPException(status_code=400, detail="Missing Google client id")
    scope = " ".join(
        [
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.modify",
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/calendar",
        ]
    )
    auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": scope,
            "state": f"user:{user.id}",
            "access_type": "offline",
            "prompt": "select_account consent",
        }
    )
    return {"status": "pending_oauth", "auth_url": auth_url}


@router.post("/onboarding/email/run_index")
def onboarding_email_run_index(
    payload: OnboardingEmailIndexRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = create_world_index_job(
        session,
        user.id,
        "email",
        {"max_messages": payload.max_messages, "since_days": payload.since_days},
    )
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


@router.post("/onboarding/images")
def onboarding_images(
    payload: OnboardingRootsRequest,
    session: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    roots = [str(root).strip() for root in payload.roots if str(root).strip()]
    _upsert_json_setting(session, ONBOARDING_IMAGES_KEY, roots)
    _set_state(session, "onboarding_images", metadata={"roots": roots})
    return {"status": "ok", "roots": roots}


@router.post("/onboarding/images/run_index")
def onboarding_images_run_index(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    roots = _get_json_setting(session, ONBOARDING_IMAGES_KEY, [])
    run = create_world_index_job(session, user.id, "images", {"roots": roots})
    enqueue_world_index_job(run)
    return {"status": "queued", "job_id": run.id}


@router.post("/onboarding/preferences")
def onboarding_preferences(
    payload: OnboardingPreferencesRequest,
    session: Session = Depends(get_db),
    _: models.User = Depends(get_current_user),
):
    prefs = {
        "default_language": payload.default_language or "de",
        "timezone": payload.timezone or "Europe/Berlin",
        "tone_preset": payload.tone_preset or "balanced",
    }
    _upsert_json_setting(session, ONBOARDING_PREFS_KEY, prefs)
    _set_state(session, "onboarding_preferences", metadata=prefs)
    return {"status": "ok", "preferences": prefs}

