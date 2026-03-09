from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from libs.core import models, personal_profile
from libs.core.schemas import (
    PersonalProfilePatch,
    PersonalProfileRead,
    ProfileOnboardingAnswerRequest,
    ProfileOnboardingQuestion,
    ProfileOnboardingQuestionsResponse,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/profile", tags=["profile"])


@router.get("", response_model=PersonalProfileRead)
def get_profile(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    profile = personal_profile.get_profile(session, user.id)
    return PersonalProfileRead(**profile)


@router.patch("", response_model=PersonalProfileRead)
def patch_profile(
    payload: PersonalProfilePatch,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    updates = payload.model_dump(exclude_none=True)
    profile = personal_profile.patch_profile(session, user.id, updates)
    return PersonalProfileRead(**profile)


@router.get("/onboarding/questions", response_model=ProfileOnboardingQuestionsResponse)
def onboarding_questions(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    prompt = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    if prompt.get("completed"):
        return ProfileOnboardingQuestionsResponse(
            module="completed",
            next_index=int(prompt.get("next_index") or 0),
            total=int(prompt.get("total") or 0),
            questions=[],
            completed=True,
            answered=int(prompt.get("answered") or 0),
            remaining=int(prompt.get("remaining") or 0),
            completeness_score=int(prompt.get("completeness_score") or 100),
            next_question_id=None,
        )
    return ProfileOnboardingQuestionsResponse(
        module=str(prompt.get("module") or "work_projects"),
        next_index=int(prompt.get("next_index") or 0),
        total=int(prompt.get("total") or 0),
        questions=[ProfileOnboardingQuestion(**item) for item in (prompt.get("questions") or [])],
        completed=False,
        answered=int(prompt.get("answered") or 0),
        remaining=int(prompt.get("remaining") or 0),
        completeness_score=int(prompt.get("completeness_score") or 0),
        next_question_id=str(prompt.get("next_question_id") or "") or None,
    )


@router.post("/onboarding/answer", response_model=PersonalProfileRead)
def onboarding_answer(
    payload: ProfileOnboardingAnswerRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        result = personal_profile.answer_onboarding_question(session, user.id, payload.question_id, payload.answer)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    profile = result.get("profile") or personal_profile.get_profile(session, user.id)
    return PersonalProfileRead(**profile)


@router.post("/onboarding/bootstrap")
def onboarding_bootstrap(
    payload: dict | None = None,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    payload = payload or {}
    result = personal_profile.bootstrap_from_chatgpt_assets(
        session,
        user.id,
        max_assets=int(payload.get("max_assets", 20)),
        max_chars=int(payload.get("max_chars", 120000)),
    )
    next_questions = personal_profile.get_onboarding_prompt(session, user.id, max_questions=1)
    return {
        "bootstrap": {
            "applied": result.get("applied", False),
            "assets_used": result.get("assets_used", 0),
            "inferred_fields": result.get("inferred_fields", []),
        },
        "profile": PersonalProfileRead(**(result.get("profile") or personal_profile.get_profile(session, user.id))),
        "next_questions": next_questions,
    }


def _banter_key(user_id: int) -> str:
    return f"assistant_banter_profile:{user_id}"


@router.get("/banter")
def get_banter_profile(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    defaults = {"enabled": True, "tease_level": 1, "humor_style": "dry"}
    row = session.query(models.Setting).filter(models.Setting.key == _banter_key(user.id)).first()
    if not row or not row.value:
        return defaults
    try:
        parsed = json.loads(row.value)
    except Exception:
        return defaults
    if not isinstance(parsed, dict):
        return defaults
    return {
        "enabled": bool(parsed.get("enabled", True)),
        "tease_level": max(0, min(3, int(parsed.get("tease_level", 1) or 1))),
        "humor_style": str(parsed.get("humor_style") or "dry").strip().lower() or "dry",
    }


@router.patch("/banter")
def patch_banter_profile(
    payload: dict,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    current = get_banter_profile(session, user)
    enabled = bool(payload.get("enabled", current["enabled"]))
    tease_level = max(0, min(3, int(payload.get("tease_level", current["tease_level"]) or 1)))
    humor_style = str(payload.get("humor_style", current["humor_style"])).strip().lower()
    if humor_style not in {"dry", "playful"}:
        humor_style = current["humor_style"]
    merged = {"enabled": enabled, "tease_level": tease_level, "humor_style": humor_style}
    encoded = json.dumps(merged, separators=(",", ":"), ensure_ascii=True)
    row = session.query(models.Setting).filter(models.Setting.key == _banter_key(user.id)).first()
    if row:
        row.value = encoded
        session.add(row)
    else:
        session.add(models.Setting(key=_banter_key(user.id), value=encoded))
    return merged
