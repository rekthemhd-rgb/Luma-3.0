from __future__ import annotations

import os
import secrets
from datetime import datetime, timedelta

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
)
from libs.core.security import hash_password

from ..deps import _hash_device_token, get_db

router = APIRouter(prefix="/setup", tags=["setup"])

SETUP_STEPS = [
    "create_owner",
    "pair_device",
    "language_defaults",
    "privacy_policy",
    "diagnostics",
]

PAIRING_TTL_MINUTES = 15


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
                detail="ATLAS_MASTER_KEY required to encrypt device tokens",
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
