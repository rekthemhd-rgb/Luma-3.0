from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models, style
from libs.core.schemas import (
    TonePreviewRequest,
    TonePreviewResponse,
    ToneProfileCreate,
    ToneProfileRead,
    ToneProfileUpdate,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/tones", tags=["tones"])


@router.get("", response_model=list[ToneProfileRead])
def list_tones(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    tones = session.query(models.ToneProfile).filter(models.ToneProfile.user_id == user.id).all()
    return [ToneProfileRead.model_validate(tone) for tone in tones]


@router.post("", response_model=ToneProfileRead)
def create_tone(
    payload: ToneProfileCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    tone = models.ToneProfile(
        user_id=user.id,
        name=payload.name,
        rules_json=payload.rules_json,
        example_pairs=payload.example_pairs,
    )
    session.add(tone)
    session.flush()
    return ToneProfileRead.model_validate(tone)


@router.put("/{tone_id}", response_model=ToneProfileRead)
def update_tone(
    tone_id: int,
    payload: ToneProfileUpdate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    tone = session.get(models.ToneProfile, tone_id)
    if not tone or tone.user_id != user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tone profile not found")
    if payload.name is not None:
        tone.name = payload.name
    if payload.rules_json is not None:
        tone.rules_json = payload.rules_json
    if payload.example_pairs is not None:
        tone.example_pairs = payload.example_pairs
    session.add(tone)
    return ToneProfileRead.model_validate(tone)


@router.post("/preview", response_model=TonePreviewResponse)
def preview_tone(
    payload: TonePreviewRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if payload.rules_json:
        tone = models.ToneProfile(user_id=user.id, name="preview", rules_json=payload.rules_json)
    elif payload.tone_profile_id:
        tone = session.get(models.ToneProfile, payload.tone_profile_id)
        if not tone or tone.user_id != user.id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tone profile not found")
    else:
        tone = style.ensure_default_tone_profile(session, user.id)
    result = style.validate_tone(payload.text, tone)
    return TonePreviewResponse(
        score=result.score,
        violations=result.violations,
        suggested_edits=result.suggested_edits,
    )
