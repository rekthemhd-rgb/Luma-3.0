from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from libs.core import approvals, alexa_tools, models
from libs.core.schemas import AlexaCommandRequest, AlexaCommandResponse, AlexaSkillRequest, AlexaSkillResponse

from ..deps import get_current_user, get_db
from .assistant_command import _run_assistant_command, build_assistant_text
from .calendar import get_calendar_client_for_user

router = APIRouter(prefix="/alexa", tags=["alexa"])

SKILL_INTENTS = [
    "JarvisCommandIntent",
    "JarvisBriefingIntent",
]


def _require_skill_token(request: Request) -> None:
    expected = os.getenv("ALEXA_SKILL_TOKEN")
    if not expected:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Alexa token not configured")
    token = request.headers.get("X-Alexa-Token")
    if not token or token != expected:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Alexa token")


def _get_skill_user(session: Session) -> models.User:
    owner = (
        session.query(models.User)
        .filter(models.User.role == models.UserRole.OWNER)
        .order_by(models.User.id.asc())
        .first()
    )
    if owner:
        return owner
    user = session.query(models.User).order_by(models.User.id.asc()).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No user available for Alexa")
    return user


def _get_alexa_client() -> alexa_tools.AlexaTool:
    base_url = os.getenv("ALEXA_PROXY_URL")
    if not base_url:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Alexa proxy not configured",
        )
    token = os.getenv("ALEXA_PROXY_TOKEN")
    return alexa_tools.AlexaProxyClient(base_url, token)


def _get_alexa_client_dep() -> alexa_tools.AlexaTool:
    return _get_alexa_client()


@router.post("/skill", response_model=AlexaCommandResponse)
def execute_alexa_command(
    payload: AlexaCommandRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    client: alexa_tools.AlexaTool = Depends(_get_alexa_client_dep),
):
    if not payload.command:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing command")

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"alexa_intent:{payload.command}",
            path="/alexa/skill",
            method="POST",
        )
    )
    result = client.execute(payload.command, payload.parameters)
    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=(
                "alexa_command:"
                f"{payload.command}:{approvals.redact_payload(payload.parameters)}"
            ),
            path="/alexa/skill",
            method="POST",
        )
    )
    return AlexaCommandResponse(
        status=result.status,
        request_id=result.request_id,
        detail=result.detail,
        payload=result.payload,
    )


@router.get("/skill/intents")
def list_skill_intents() -> dict:
    return {"intents": SKILL_INTENTS}


@router.post("/webhook", response_model=AlexaSkillResponse)
def handle_alexa_webhook(
    payload: AlexaSkillRequest,
    request: Request,
    session: Session = Depends(get_db),
):
    _require_skill_token(request)
    user = _get_skill_user(session)
    try:
        tool = get_calendar_client_for_user(session, user)
    except HTTPException:
        tool = None
    task = _run_assistant_command(
        {"text": payload.utterance, "channel": "alexa", "session_id": payload.session_id},
        session,
        user,
        tool,
    )
    response_text = build_assistant_text(task)
    return AlexaSkillResponse(response_text=response_text)

