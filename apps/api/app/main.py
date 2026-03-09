from __future__ import annotations

from fastapi import FastAPI, Request
import json
import logging
import uuid
from fastapi.middleware.cors import CORSMiddleware
import os

from libs.core import models
from libs.core.database import Base, engine, get_session

from .rate_limit import rate_limit_middleware
from .routers import (
    admin_sql,
    auth,
    autonomy,
    audit_logs,
    approvals,
    attention,
    alexa,
    backup,
    coach,
    assistant_command,
    assistant_query,
    assistant_voice,
    stt,
    calendar,
    calls,
    capture,
    cognitive_mirror,
    connectors,
    contacts,
    conversations,
    data,
    dev_copilot,
    devmode,
    devops,
    devices,
    pairing,
    diagnostics,
    improvements,
    email,
    events,
    followups,
    files,
    research,
    goals,
    hud,
    incidents,
    ideas,
    learning,
    location,
    mobility,
    pc_control,
    planning,
    profile,
    nav,
    privacy,
    smarthome,
    trading,
    vision,
    memory,
    memory_items,
    people,
    safety,
    scenes,
    self_update,
    second_brain,
    setup,
    vault,
    smalltalk,
    settings,
    sessions,
    step_runs,
    tones,
    task_runs,
    tasks,
    users,
    user_model,
    world,
    work_style,
    whoami,
)

from .routers.auth import ensure_default_owner

app = FastAPI(title="Jarvis API")
logger = logging.getLogger("jarvis")
logging.basicConfig(level=logging.INFO)

cors_origins = [origin.strip() for origin in os.getenv("CORS_ALLOW_ORIGINS", "*").split(",") if origin.strip()]
app_env = os.getenv("JARVIS_ENV", "development").lower()
if app_env == "production":
    if not cors_origins or "*" in cors_origins:
        raise RuntimeError("CORS_ALLOW_ORIGINS must be explicit (no '*') in production")

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup() -> None:
    database_url = os.getenv("DATABASE_URL", "").lower()
    bootstrap_schema = os.getenv("JARVIS_BOOTSTRAP_SCHEMA", "false").lower() in {"1", "true", "yes", "on"}
    if bootstrap_schema or database_url.startswith("sqlite"):
        Base.metadata.create_all(bind=engine)
    with get_session() as session:
        ensure_default_owner(session)
        if not session.query(models.Setting).filter(models.Setting.key == "kill_switch").first():
            session.add(models.Setting(key="kill_switch", value="false"))
        if not session.query(models.Setting).filter(models.Setting.key == "smalltalk_enabled").first():
            session.add(models.Setting(key="smalltalk_enabled", value="true"))
        if not session.query(models.Setting).filter(models.Setting.key == "voice_always_on").first():
            session.add(models.Setting(key="voice_always_on", value="false"))


@app.middleware("http")
async def apply_rate_limits(request: Request, call_next):
    return await rate_limit_middleware(request, call_next)


@app.middleware("http")
async def audit_middleware(request: Request, call_next):
    correlation_id = request.headers.get("x-correlation-id", str(uuid.uuid4()))
    request.state.correlation_id = correlation_id
    response = await call_next(request)
    response.headers["x-correlation-id"] = correlation_id
    with get_session() as session:
        actor_id = None
        log = models.AuditLog(
            actor_id=actor_id,
            action=request.url.path,
            path=request.url.path,
            method=request.method,
            correlation_id=correlation_id,
        )
        session.add(log)
    logger.info(
        json.dumps(
            {
                "event": "http_request",
                "path": request.url.path,
                "method": request.method,
                "status_code": response.status_code,
                "correlation_id": correlation_id,
            }
        )
    )
    return response


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict:
    with get_session() as session:
        session.query(models.User).limit(1).all()
    return {"status": "ready"}


app.include_router(admin_sql.router)
app.include_router(auth.router)
app.include_router(approvals.router)
app.include_router(autonomy.router)
app.include_router(attention.router)
app.include_router(coach.router)
app.include_router(alexa.router)
app.include_router(backup.router)
app.include_router(assistant_command.router)
app.include_router(assistant_command.device_router)
app.include_router(assistant_query.router)
app.include_router(assistant_voice.router)
app.include_router(stt.router)
app.include_router(calendar.router)
app.include_router(calls.router)
app.include_router(capture.router)
app.include_router(cognitive_mirror.router)
app.include_router(connectors.router)
app.include_router(contacts.router)
app.include_router(contacts.relationships_router)
app.include_router(conversations.router)
app.include_router(data.router)
app.include_router(dev_copilot.router)
app.include_router(devmode.router)
app.include_router(devops.router)
app.include_router(devops.router)
app.include_router(email.router)
app.include_router(events.router)
app.include_router(followups.router)
app.include_router(files.router)
app.include_router(work_style.router)
app.include_router(learning.router)
app.include_router(ideas.router)
app.include_router(research.router)
app.include_router(users.router)
app.include_router(whoami.router)
app.include_router(devices.router)
app.include_router(pairing.router)
app.include_router(diagnostics.router)
app.include_router(improvements.router)
app.include_router(goals.router)
app.include_router(hud.router)
app.include_router(tasks.router)
app.include_router(task_runs.router)
app.include_router(step_runs.router)
app.include_router(memory.router)
app.include_router(memory_items.router)
app.include_router(people.router)
app.include_router(privacy.router)
app.include_router(safety.router)
app.include_router(scenes.router)
app.include_router(self_update.router)
app.include_router(second_brain.router)
app.include_router(setup.router)
app.include_router(vault.router)
app.include_router(smalltalk.router)
app.include_router(smalltalk.history_router)
app.include_router(incidents.router)
app.include_router(settings.router)
app.include_router(sessions.router)
app.include_router(tones.router)
app.include_router(audit_logs.router)
app.include_router(location.router)
app.include_router(mobility.router)
app.include_router(pc_control.router)
app.include_router(planning.router)
app.include_router(profile.router)
app.include_router(nav.router)
app.include_router(smarthome.router)
app.include_router(trading.router)
app.include_router(vision.router)
app.include_router(world.router)
app.include_router(user_model.router)
app.add_api_websocket_route("/ws/hud", hud.hud_stream)

