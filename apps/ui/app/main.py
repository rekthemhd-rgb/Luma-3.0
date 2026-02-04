from __future__ import annotations

import asyncio
import base64
import io
import json
import os
from datetime import datetime, timedelta
from typing import Any

import httpx
import qrcode
from fastapi import Cookie, FastAPI, Form, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

API_URL = os.getenv("API_URL", "http://api:8000")
DESKCAM_URL = os.getenv("DESKCAM_URL")

app = FastAPI(title="Atlas UI")
templates = Jinja2Templates(directory="app/templates")


def get_headers(token: str | None) -> dict:
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _resolve_token(request: Request, access_token: str | None) -> str | None:
    return access_token or request.query_params.get("device_token")


def _deskcam_url(path: str) -> str | None:
    if not DESKCAM_URL:
        return None
    return f"{DESKCAM_URL.rstrip('/')}{path}"


def _pairing_payload(pairing_token: str) -> str:
    return f"atlas-pair:{pairing_token}"


def _make_pairing_qr(pairing_token: str) -> str:
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(_pairing_payload(pairing_token))
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("utf-8")
    return f"data:image/png;base64,{encoded}"


async def _fetch_setup_status(client: httpx.AsyncClient) -> dict:
    res = await client.get(f"{API_URL}/setup/status")
    if res.status_code != 200:
        return {"steps": []}
    return res.json()


@app.get("/", response_class=HTMLResponse)
async def index(request: Request, access_token: str | None = Cookie(default=None)):
    session_language = None
    if access_token:
        async with httpx.AsyncClient() as client:
            res = await client.get(f"{API_URL}/sessions/current", headers=get_headers(access_token))
        if res.status_code == 200 and res.json():
            session_language = res.json().get("language")
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "token": access_token,
            "api_url": API_URL,
            "cards": [],
            "session_language": session_language,
        },
    )


@app.get("/data/search", response_class=HTMLResponse)
async def data_search(request: Request, access_token: str | None = Cookie(default=None)):
    query = request.query_params.get("q", "").strip()
    results: list[dict] = []
    if query and access_token:
        async with httpx.AsyncClient() as client:
            res = await client.post(
                f"{API_URL}/data/query",
                json={"q": query, "filters": {"limit": 25}},
                headers=get_headers(access_token),
            )
        if res.status_code == 200:
            results = res.json().get("results", [])
    return templates.TemplateResponse(
        "data_search.html",
        {
            "request": request,
            "query": query,
            "results": results,
        },
    )


@app.get("/setup", response_class=HTMLResponse)
async def setup_wizard(request: Request):
    async with httpx.AsyncClient() as client:
        status_res = await _fetch_setup_status(client)
    device_token = request.query_params.get("device_token")
    pairing_token = request.query_params.get("pairing_token")
    pairing_expires_at = request.query_params.get("pairing_expires_at")
    pairing_qr = _make_pairing_qr(pairing_token) if pairing_token else None
    diagnostics = None
    if request.query_params.get("diagnostics") == "1":
        diagnostics = status_res.get("steps", [])
    return templates.TemplateResponse(
        "setup.html",
        {
            "request": request,
            "status": status_res,
            "device_token": device_token,
            "pairing_token": pairing_token,
            "pairing_expires_at": pairing_expires_at,
            "pairing_qr": pairing_qr,
            "diagnostics": diagnostics,
        },
    )


@app.post("/setup/complete")
async def setup_complete(
    request: Request,
    step: str = Form(...),
    owner_email: str | None = Form(default=None),
    owner_password: str | None = Form(default=None),
    device_name: str | None = Form(default=None),
    device_type: str | None = Form(default=None),
    device_scopes: str | None = Form(default=None),
    language: str | None = Form(default=None),
    store_audio_default: str | None = Form(default=None),
    store_transcript_default: str | None = Form(default=None),
    retention_days_transcripts: str | None = Form(default=None),
    retention_days_summaries: str | None = Form(default=None),
    retention_days_vision_observations: str | None = Form(default=None),
    retention_days_vision_snapshots: str | None = Form(default=None),
):
    payload: dict = {"step": step}
    if owner_email:
        payload["owner_email"] = owner_email
    if owner_password:
        payload["owner_password"] = owner_password
    if device_name:
        payload["device_name"] = device_name
    if device_type:
        payload["device_type"] = device_type
    if device_scopes:
        payload["device_scopes"] = [scope.strip() for scope in device_scopes.split(",") if scope.strip()]
    if language:
        payload["language"] = language
    if store_audio_default is not None:
        payload["store_audio_default"] = store_audio_default.lower() == "true"
    if store_transcript_default is not None:
        payload["store_transcript_default"] = store_transcript_default.lower() == "true"
    if retention_days_transcripts:
        payload["retention_days_transcripts"] = int(retention_days_transcripts)
    if retention_days_summaries:
        payload["retention_days_summaries"] = int(retention_days_summaries)
    if retention_days_vision_observations:
        payload["retention_days_vision_observations"] = int(retention_days_vision_observations)
    if retention_days_vision_snapshots:
        payload["retention_days_vision_snapshots"] = int(retention_days_vision_snapshots)

    async with httpx.AsyncClient() as client:
        res = await client.post(f"{API_URL}/setup/complete_step", json=payload)
    device_token = res.json().get("device_token") if res.status_code == 200 else None
    pairing_token = res.json().get("pairing_token") if res.status_code == 200 else None
    pairing_expires_at = res.json().get("pairing_expires_at") if res.status_code == 200 else None
    redirect_url = "/setup"
    if device_token:
        redirect_url = f"/setup?device_token={device_token}"
    if pairing_token:
        redirect_url = f"/setup?pairing_token={pairing_token}"
        if pairing_expires_at:
            redirect_url = f"{redirect_url}&pairing_expires_at={pairing_expires_at}"
    return RedirectResponse(redirect_url, status_code=303)


@app.post("/setup/diagnostics")
async def setup_diagnostics():
    async with httpx.AsyncClient() as client:
        await client.post(f"{API_URL}/setup/run_diagnostics")
    return RedirectResponse("/setup?diagnostics=1", status_code=303)


@app.post("/login")
async def login(response: Response, email: str = Form(...), password: str = Form(...)):
    async with httpx.AsyncClient() as client:
        res = await client.post(
            f"{API_URL}/auth/login",
            data={"username": email, "password": password},
        )
    if res.status_code != 200:
        return RedirectResponse("/", status_code=303)
    token = res.json().get("access_token")
    redirect = RedirectResponse("/", status_code=303)
    redirect.set_cookie("access_token", token, httponly=True)
    return redirect


@app.post("/logout")
async def logout():
    redirect = RedirectResponse("/", status_code=303)
    redirect.delete_cookie("access_token")
    return redirect


@app.get("/tasks", response_class=HTMLResponse)
async def task_list(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/tasks", headers=get_headers(access_token))
    tasks = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "tasks.html",
        {"request": request, "tasks": tasks},
    )


@app.post("/tasks")
async def create_task(
    name: str = Form(...),
    description: str = Form("") ,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/tasks",
            json={"name": name, "description": description or None},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/", status_code=303)


@app.post("/assistant-command")
async def assistant_command(
    text: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/assistant-command",
            json={"text": text},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/", status_code=303)


@app.get("/incidents", response_class=HTMLResponse)
async def incidents_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/incidents", headers=get_headers(access_token))
    incidents = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "incidents.html",
        {"request": request, "incidents": incidents},
    )


@app.get("/contacts", response_class=HTMLResponse)
async def contacts_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/contacts", headers=get_headers(access_token))
        contacts = res.json() if res.status_code == 200 else []
        relationships: dict[int, list[dict]] = {}
        for contact in contacts:
            rel = await client.get(
                f"{API_URL}/relationships/{contact['id']}",
                headers=get_headers(access_token),
            )
            relationships[contact["id"]] = rel.json() if rel.status_code == 200 else []
    return templates.TemplateResponse(
        "contacts.html",
        {
            "request": request,
            "contacts": contacts,
            "relationships": relationships,
        },
    )


@app.post("/contacts/{contact_id}")
async def update_contact(
    contact_id: int,
    name: str = Form(...),
    primary_email: str = Form(""),
    company: str = Form(""),
    role: str = Form(""),
    relationship_type: str = Form("unknown"),
    tone_profile_id: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "name": name,
        "primary_email": primary_email or None,
        "company": company or None,
        "role": role or None,
        "relationship_type": relationship_type or None,
    }
    if tone_profile_id:
        payload["tone_profile_id"] = int(tone_profile_id)
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/contacts/{contact_id}",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/contacts", status_code=303)


@app.get("/follow-ups", response_class=HTMLResponse)
async def followups_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/follow-ups", headers=get_headers(access_token))
        followups = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "followups.html",
        {"request": request, "followups": followups},
    )


@app.get("/conversations", response_class=HTMLResponse)
async def conversations_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/conversations", headers=get_headers(access_token))
    conversations = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "conversations.html",
        {"request": request, "conversations": conversations},
    )


@app.get("/conversations/{session_id}", response_class=HTMLResponse)
async def conversation_detail(
    session_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/conversations/{session_id}", headers=get_headers(access_token))
    conversation = res.json() if res.status_code == 200 else None
    return templates.TemplateResponse(
        "conversation_detail.html",
        {"request": request, "conversation": conversation},
    )


@app.post("/conversations/{session_id}/entities/decide")
async def decide_conversation_entity(
    session_id: int,
    entity_id: str = Form(...),
    decision: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    accepted_ids = [entity_id] if decision == "accept" else []
    rejected_ids = [entity_id] if decision == "reject" else []
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/conversations/{session_id}/entities/decide",
            json={"accepted_ids": accepted_ids, "rejected_ids": rejected_ids},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/", status_code=303)


@app.post("/follow-ups/{followup_id}")
async def update_followup(
    followup_id: int,
    status: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/follow-ups/{followup_id}",
            json={"status": status},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/follow-ups", status_code=303)


@app.get("/learning", response_class=HTMLResponse)
async def learning_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/learning/adjustments", headers=get_headers(access_token))
        behavior_res = await client.get(f"{API_URL}/learning/behavior", headers=get_headers(access_token))
        goals_res = await client.get(f"{API_URL}/learning/goals", headers=get_headers(access_token))
        adjustments = res.json() if res.status_code == 200 else []
        behavior = behavior_res.json() if behavior_res.status_code == 200 else {}
        goals = goals_res.json() if goals_res.status_code == 200 else []
    return templates.TemplateResponse(
        "learning.html",
        {"request": request, "adjustments": adjustments, "behavior": behavior, "goals": goals},
    )




@app.get("/diagnostics", response_class=HTMLResponse)
async def diagnostics_view(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    diagnostics = {}
    status = None
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/diagnostics", headers=get_headers(token))
    if res.status_code == 200:
        diagnostics = res.json()
    else:
        status = res.status_code
    return templates.TemplateResponse(
        "diagnostics.html",
        {
            "request": request,
            "diagnostics": diagnostics,
            "status": status,
        },
    )


@app.get("/improvements", response_class=HTMLResponse)
async def improvements_view(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    improvements = []
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/improvements", headers=get_headers(token))
    if res.status_code == 200:
        improvements = res.json()
    return templates.TemplateResponse(
        "improvements.html",
        {"request": request, "improvements": improvements},
    )


@app.post("/improvements")
async def create_improvement(
    request: Request,
    text: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/improvements",
            json={"text": text},
            headers=get_headers(token),
        )
    return RedirectResponse("/improvements", status_code=303)


@app.post("/improvements/{improvement_id}/clarify")
async def clarify_improvement(
    improvement_id: int,
    request: Request,
    title: str = Form(""),
    acceptance_criteria_md: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    payload = {
        "title": title or None,
        "acceptance_criteria_md": acceptance_criteria_md or None,
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/improvements/{improvement_id}/clarify",
            json=payload,
            headers=get_headers(token),
        )
    return RedirectResponse("/improvements/tickets", status_code=303)


@app.get("/improvements/tickets", response_class=HTMLResponse)
async def improvement_tickets_view(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    tickets = []
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/improvements/tickets", headers=get_headers(token))
    if res.status_code == 200:
        tickets = res.json()
    return templates.TemplateResponse(
        "improvement_tickets.html",
        {"request": request, "tickets": tickets},
    )


@app.post("/improvements/tickets/{ticket_id}/plan")
async def plan_improvement_ticket(
    ticket_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/improvements/tickets/{ticket_id}/plan",
            headers=get_headers(token),
        )
    return RedirectResponse("/improvements/tickets", status_code=303)


@app.post("/improvements/tickets/{ticket_id}/patches")
async def create_improvement_patch(
    ticket_id: int,
    request: Request,
    diff: str = Form(...),
    test_results_json: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    payload: dict[str, Any] = {"diff": diff}
    if test_results_json.strip():
        try:
            payload["test_results_json"] = json.loads(test_results_json)
        except json.JSONDecodeError:
            payload["test_results_json"] = {"raw": test_results_json}
    async with httpx.AsyncClient() as client:
        res = await client.post(
            f"{API_URL}/improvements/tickets/{ticket_id}/patches",
            json=payload,
            headers=get_headers(token),
        )
    patch_id = None
    if res.status_code == 201:
        patch_id = res.json().get("id")
    if patch_id:
        return RedirectResponse(f"/improvements/patches/{patch_id}", status_code=303)
    return RedirectResponse("/improvements/tickets", status_code=303)


@app.get("/improvements/patches/{patch_id}", response_class=HTMLResponse)
async def improvement_patch_view(
    patch_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    patch = {}
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/improvements/patches/{patch_id}", headers=get_headers(token))
    if res.status_code == 200:
        patch = res.json()
    return templates.TemplateResponse(
        "improvement_patch.html",
        {"request": request, "patch": patch},
    )


@app.get("/backup", response_class=HTMLResponse)
async def backup_panel(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    backups = []
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/backup/list", headers=get_headers(token))
    if res.status_code == 200:
        backups = res.json()
    return templates.TemplateResponse(
        "backup.html",
        {"request": request, "backups": backups},
    )


@app.get("/self-update", response_class=HTMLResponse)
async def self_update_panel(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    releases = []
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/self-update/releases", headers=get_headers(token))
    if res.status_code == 200:
        releases = res.json()
    return templates.TemplateResponse(
        "self_update.html",
        {"request": request, "releases": releases},
    )


@app.post("/self-update/deploy")
async def request_self_update_deploy(
    request: Request,
    version: str = Form(...),
    use_built_images_only: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    payload = {
        "version": version,
        "use_built_images_only": bool(use_built_images_only.strip()),
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/self-update/deploy",
            json=payload,
            headers=get_headers(token),
        )
    return RedirectResponse("/self-update", status_code=303)


@app.post("/self-update/rollback")
async def request_self_update_rollback(
    request: Request,
    release_id: int = Form(...),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/self-update/rollback/{release_id}",
            headers=get_headers(token),
        )
    return RedirectResponse("/self-update", status_code=303)


@app.post("/backup/run")
async def run_backup(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(f"{API_URL}/backup/run", headers=get_headers(token))
    return RedirectResponse("/backup", status_code=303)


@app.post("/backup/restore")
async def restore_backup(
    request: Request,
    backup_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/backup/restore/{backup_id}",
            headers=get_headers(token),
        )
    return RedirectResponse("/backup", status_code=303)


@app.get("/vault/inbox", response_class=HTMLResponse)
async def vault_inbox(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/vault/assets?inbox=true", headers=get_headers(access_token))
    assets = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "vault_inbox.html",
        {"request": request, "assets": assets},
    )


@app.get("/vault/library", response_class=HTMLResponse)
async def vault_library(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/vault/assets", headers=get_headers(access_token))
    assets = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "vault_library.html",
        {"request": request, "assets": assets},
    )


@app.get("/vault/folders", response_class=HTMLResponse)
async def vault_folders(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        folders_res = await client.get(f"{API_URL}/vault/folders", headers=get_headers(access_token))
        proposals_res = await client.get(
            f"{API_URL}/vault/folders/proposals",
            headers=get_headers(access_token),
        )
    folders = folders_res.json() if folders_res.status_code == 200 else []
    proposals = proposals_res.json() if proposals_res.status_code == 200 else []
    return templates.TemplateResponse(
        "vault_folders.html",
        {"request": request, "folders": folders, "proposals": proposals},
    )


@app.post("/vault/folders")
async def create_vault_folder(
    name: str = Form(...),
    rule_json: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    try:
        payload = {"name": name, "rule_json": json.loads(rule_json)}
    except json.JSONDecodeError:
        payload = {"name": name, "rule_json": {}}
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/vault/folders",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/vault/folders", status_code=303)


@app.post("/vault/folders/{folder_id}/delete")
async def delete_vault_folder(
    folder_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.delete(
            f"{API_URL}/vault/folders/{folder_id}",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/vault/folders", status_code=303)


@app.get("/dev/projects", response_class=HTMLResponse)
async def dev_projects(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        projects_res = await client.get(f"{API_URL}/dev/projects", headers=get_headers(access_token))
        patches_res = await client.get(f"{API_URL}/dev/patches", headers=get_headers(access_token))
        runs_res = await client.get(f"{API_URL}/dev/runs", headers=get_headers(access_token))
    projects = projects_res.json() if projects_res.status_code == 200 else []
    patches = patches_res.json() if patches_res.status_code == 200 else []
    runs = runs_res.json() if runs_res.status_code == 200 else []
    return templates.TemplateResponse(
        "dev_projects.html",
        {"request": request, "projects": projects, "patches": patches, "runs": runs},
    )


@app.post("/dev/projects")
async def create_dev_project(
    name: str = Form(...),
    repo_url_or_path: str = Form(...),
    stack: str = Form(""),
    goals: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "name": name,
        "repo_url_or_path": repo_url_or_path,
        "stack": stack or None,
        "goals": [goal.strip() for goal in goals.splitlines() if goal.strip()],
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/dev/projects",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/dev/projects", status_code=303)


@app.post("/dev/projects/{project_id}/plan")
async def create_dev_plan(
    project_id: int,
    goals: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    payload = {"goals": [goal.strip() for goal in goals.splitlines() if goal.strip()]}
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/dev/projects/{project_id}/plan",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/dev/projects", status_code=303)


@app.post("/dev/patch")
async def create_dev_patch(
    project_id: str = Form(...),
    files: str = Form(...),
    diff: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "project_id": int(project_id),
        "files": [item.strip() for item in files.splitlines() if item.strip()],
        "diff": diff,
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/dev/patch",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/dev/projects", status_code=303)


@app.post("/dev/patches/{patch_id}/apply")
async def apply_dev_patch(
    patch_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/dev/patches/{patch_id}/apply",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/dev/projects", status_code=303)


@app.post("/dev/run")
async def run_dev_command(
    command: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/dev/run",
            json={"command": command},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/dev/projects", status_code=303)


@app.get("/ideas", response_class=HTMLResponse)
async def ideas_dashboard(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        ideas_res = await client.get(f"{API_URL}/ideas", headers=get_headers(access_token))
    ideas = ideas_res.json() if ideas_res.status_code == 200 else []
    return templates.TemplateResponse(
        "ideas.html",
        {"request": request, "ideas": ideas},
    )


@app.post("/ideas")
async def create_idea(
    title: str = Form(...),
    description: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    payload = {"title": title, "description": description, "source": "ui"}
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/ideas",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/ideas", status_code=303)


@app.post("/ideas/{idea_id}/evaluate")
async def evaluate_idea(
    idea_id: int,
    value: str = Form(...),
    feasibility: str = Form(...),
    risk: str = Form(...),
    next_steps: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "value": value,
        "feasibility": feasibility,
        "risk": risk,
        "next_steps": [step.strip() for step in next_steps.splitlines() if step.strip()],
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/ideas/{idea_id}/evaluate",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/ideas", status_code=303)


@app.post("/ideas/{idea_id}/decision")
async def decide_idea(
    idea_id: int,
    decision: str = Form(...),
    rationale: str = Form(...),
    alternatives: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "decision": decision,
        "rationale": rationale,
        "alternatives": [item.strip() for item in alternatives.splitlines() if item.strip()],
    }
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/ideas/{idea_id}/decision",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/ideas", status_code=303)


@app.post("/ideas/{idea_id}/convert")
async def convert_idea(
    idea_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/ideas/{idea_id}/convert",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/ideas", status_code=303)


@app.get("/people", response_class=HTMLResponse)
async def people_gallery(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        labels_res = await client.get(f"{API_URL}/people/labels", headers=get_headers(access_token))
    labels = labels_res.json() if labels_res.status_code == 200 else []
    return templates.TemplateResponse(
        "people_gallery.html",
        {"request": request, "labels": labels},
    )


@app.get("/people/labels", response_class=HTMLResponse)
async def people_labels(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        labels_res = await client.get(f"{API_URL}/people/labels", headers=get_headers(access_token))
    labels = labels_res.json() if labels_res.status_code == 200 else []
    return templates.TemplateResponse(
        "people_labels.html",
        {"request": request, "labels": labels},
    )


@app.post("/people/labels")
async def create_people_label(
    display_name: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/people/labels",
            json={"display_name": display_name},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/people/labels", status_code=303)


@app.post("/people/assign")
async def assign_face_label(
    asset_id: str = Form(...),
    face_id: str = Form(...),
    person_label_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/people/assign",
            json={
                "asset_id": int(asset_id),
                "face_id": int(face_id),
                "person_label_id": int(person_label_id),
            },
            headers=get_headers(access_token),
    )
    return RedirectResponse("/people/labels", status_code=303)


@app.post("/people/labels/{label_id}/forget")
async def forget_people_label(
    label_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/people/labels/{label_id}/forget",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/people/labels", status_code=303)


@app.get("/vault/videos", response_class=HTMLResponse)
async def vault_videos(request: Request, access_token: str | None = Cookie(default=None), query: str = ""):
    results = []
    if query:
        async with httpx.AsyncClient() as client:
            res = await client.get(
                f"{API_URL}/vault/search",
                params={"q": query, "type": "video"},
                headers=get_headers(access_token),
            )
        results = res.json().get("results", []) if res.status_code == 200 else []
    return templates.TemplateResponse(
        "vault_videos.html",
        {"request": request, "results": results, "query": query},
    )


@app.post("/learning/{adjustment_id}")
async def update_learning(
    adjustment_id: int,
    status: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/learning/adjustments/{adjustment_id}",
            json={"status": status},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/learning", status_code=303)


@app.post("/learning/goals")
async def create_learning_goal(
    direction: str = Form(...),
    description: str = Form(...),
    context: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {"direction": direction, "description": description}
    if context:
        payload["context"] = context
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/learning/goals",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/learning", status_code=303)


@app.post("/learning/goals/{goal_id}")
async def update_learning_goal(
    goal_id: int,
    active: str = Form("true"),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/learning/goals/{goal_id}",
            json={"active": active.lower() == "true"},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/learning", status_code=303)


@app.get("/timeline", response_class=HTMLResponse)
async def timeline_view(request: Request, access_token: str | None = Cookie(default=None)):
    events = []
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/planning/today", headers=get_headers(access_token))
    if res.status_code == 200:
        events = res.json().get("events", [])
    return templates.TemplateResponse(
        "timeline.html",
        {"request": request, "events": events},
    )


@app.get("/smarthome", response_class=HTMLResponse)
async def smarthome_view(request: Request, access_token: str | None = Cookie(default=None)):
    entities = []
    scenes = []
    async with httpx.AsyncClient() as client:
        entities_res = await client.get(f"{API_URL}/smarthome/entities", headers=get_headers(access_token))
        scenes_res = await client.get(f"{API_URL}/smarthome/scenes", headers=get_headers(access_token))
    if entities_res.status_code == 200:
        entities = entities_res.json()
    if scenes_res.status_code == 200:
        scenes = scenes_res.json()
    return templates.TemplateResponse(
        "smarthome.html",
        {"request": request, "entities": entities, "scenes": scenes},
    )


@app.post("/smarthome/config")
async def update_smarthome_config(
    base_url: str = Form(...),
    token: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/smarthome/config",
            json={"base_url": base_url, "token": token},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/smarthome", status_code=303)


@app.post("/smarthome/scene")
async def trigger_smarthome_scene(
    entity_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/smarthome/scene",
            json={"entity_id": entity_id},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/smarthome", status_code=303)


@app.post("/smarthome/action")
async def trigger_smarthome_action(
    entity_id: str = Form(...),
    domain: str = Form(...),
    service: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/smarthome/action",
            json={"entity_id": entity_id, "domain": domain, "service": service},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/smarthome", status_code=303)


@app.get("/email", response_class=HTMLResponse)
async def email_view(
    request: Request,
    q: str | None = None,
    draft_id: str | None = None,
    confirmation_token: str | None = None,
    access_token: str | None = Cookie(default=None),
):
    messages = []
    projects = []
    if q:
        async with httpx.AsyncClient() as client:
            res = await client.get(f"{API_URL}/email/search", params={"q": q}, headers=get_headers(access_token))
        if res.status_code == 200:
            messages = res.json().get("messages", [])
    async with httpx.AsyncClient() as client:
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
        projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": messages,
            "query": q or "",
            "draft_id": draft_id,
            "confirmation_token": confirmation_token,
            "inbox_items": [],
            "thread": None,
            "draft_options": [],
            "projects": projects,
            "project": None,
        },
    )


@app.get("/email/inbox", response_class=HTMLResponse)
async def email_inbox(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/email/inbox", headers=get_headers(access_token))
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
    inbox_items = res.json() if res.status_code == 200 else []
    projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": [],
            "query": "",
            "draft_id": None,
            "confirmation_token": None,
            "inbox_items": inbox_items,
            "thread": None,
            "draft_options": [],
            "projects": projects,
            "project": None,
        },
    )


@app.get("/email/thread/{thread_id}", response_class=HTMLResponse)
async def email_thread(
    thread_id: str,
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/email/thread/{thread_id}", headers=get_headers(access_token))
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
    thread = res.json() if res.status_code == 200 else None
    projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": [],
            "query": "",
            "draft_id": None,
            "confirmation_token": None,
            "inbox_items": [],
            "thread": thread,
            "draft_options": [],
            "projects": projects,
            "project": None,
        },
    )


@app.post("/email/draft-reply", response_class=HTMLResponse)
async def email_draft_reply(
    request: Request,
    thread_id: str = Form(...),
    stance: str = Form(...),
    constraints: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        reply = await client.post(
            f"{API_URL}/email/draft_reply",
            json={"thread_id": thread_id, "stance": stance, "constraints": constraints or None},
            headers=get_headers(access_token),
        )
        thread = await client.get(f"{API_URL}/email/thread/{thread_id}", headers=get_headers(access_token))
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
    draft_options = reply.json().get("options", []) if reply.status_code == 200 else []
    thread_payload = thread.json() if thread.status_code == 200 else None
    projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": [],
            "query": "",
            "draft_id": None,
            "confirmation_token": None,
            "inbox_items": [],
            "thread": thread_payload,
            "draft_options": draft_options,
            "projects": projects,
            "project": None,
        },
    )


@app.post("/email/draft-reply-capsule", response_class=HTMLResponse)
async def email_draft_reply_capsule(
    request: Request,
    thread_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    stance = "Reply with clear next steps using the context capsules."
    async with httpx.AsyncClient() as client:
        reply = await client.post(
            f"{API_URL}/email/draft_reply",
            json={"thread_id": thread_id, "stance": stance, "constraints": None},
            headers=get_headers(access_token),
        )
        thread = await client.get(f"{API_URL}/email/thread/{thread_id}", headers=get_headers(access_token))
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
    draft_options = reply.json().get("options", []) if reply.status_code == 200 else []
    thread_payload = thread.json() if thread.status_code == 200 else None
    projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": [],
            "query": "",
            "draft_id": None,
            "confirmation_token": None,
            "inbox_items": [],
            "thread": thread_payload,
            "draft_options": draft_options,
            "projects": projects,
            "project": None,
        },
    )


@app.get("/email/projects/{project_id}", response_class=HTMLResponse)
async def email_project(
    project_id: int,
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        project_res = await client.get(f"{API_URL}/email/projects/{project_id}", headers=get_headers(access_token))
        projects_res = await client.get(f"{API_URL}/email/projects", headers=get_headers(access_token))
    project = project_res.json() if project_res.status_code == 200 else None
    projects = projects_res.json() if projects_res.status_code == 200 else []
    return templates.TemplateResponse(
        "email.html",
        {
            "request": request,
            "messages": [],
            "query": "",
            "draft_id": None,
            "confirmation_token": None,
            "inbox_items": [],
            "thread": None,
            "draft_options": [],
            "projects": projects,
            "project": project,
        },
    )


@app.post("/email/send-draft")
async def request_send_draft(
    draft_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/email/send_draft",
            json={"draft_id": draft_id},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/approvals", status_code=303)


@app.get("/hud/cards", response_class=HTMLResponse)
async def hud_cards(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/hud/cards", headers=get_headers(access_token))
    cards = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "hud_cards.html",
        {"request": request, "cards": cards},
    )


@app.post("/hud/{card_id}/pin")
async def pin_hud_card(
    card_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/hud/pin",
            json={"card_id": card_id},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/", status_code=303)


@app.post("/hud/{card_id}/unpin")
async def unpin_hud_card(
    card_id: int,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/hud/unpin",
            json={"card_id": card_id},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/", status_code=303)


@app.get("/world", response_class=HTMLResponse)
async def world_state(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/world/state/latest", headers=get_headers(access_token))
    snapshot = res.json() if res.status_code == 200 else None
    return templates.TemplateResponse(
        "world_state.html",
        {"request": request, "snapshot": snapshot},
    )


@app.get("/attention", response_class=HTMLResponse)
async def attention_feed(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/attention/queue", headers=get_headers(access_token))
    decisions = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "attention.html",
        {"request": request, "decisions": decisions},
    )


@app.post("/attention/ack")
async def attention_ack(
    decision_id: int = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/attention/ack",
            json={"decision_id": decision_id},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/attention", status_code=303)


@app.get("/calls", response_class=HTMLResponse)
async def calls_view(
    request: Request,
    call_id: str | None = None,
    confirmation_token: str | None = None,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/calls", headers=get_headers(access_token))
        policy_res = await client.get(f"{API_URL}/calls/policy", headers=get_headers(access_token))
    calls = res.json() if res.status_code == 200 else []
    policy = policy_res.json() if policy_res.status_code == 200 else {}
    missed_calls = [
        call
        for call in calls
        if call.get("status") in {"rejected", "blocked", "missed"}
        or call.get("routing_action") in {"rejected", "blocked"}
    ]
    voicemail_calls = [
        call
        for call in calls
        if call.get("status") in {"voicemail", "assistant"}
        or call.get("routing_action") in {"voicemail", "assistant", "callback", "schedule"}
    ]
    transcript_calls = [call for call in calls if call.get("transcript")]
    return templates.TemplateResponse(
        "calls.html",
        {
            "request": request,
            "calls": calls,
            "call_id": call_id,
            "confirmation_token": confirmation_token,
            "policy": policy,
            "missed_calls": missed_calls,
            "voicemail_calls": voicemail_calls,
            "transcript_calls": transcript_calls,
        },
    )


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_view(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/privacy/policy", headers=get_headers(access_token))
    policy = res.json() if res.status_code == 200 else {}
    return templates.TemplateResponse(
        "privacy.html",
        {
            "request": request,
            "policy": policy,
        },
    )


@app.post("/privacy/policy")
async def update_privacy_policy(
    store_audio_default: str = Form("false"),
    store_transcript_default: str = Form("true"),
    retention_days_transcripts: int = Form(...),
    retention_days_summaries: int = Form(...),
    retention_days_vision_observations: int = Form(...),
    retention_days_vision_snapshots: int = Form(...),
    auto_purge_enabled: str = Form("true"),
    access_token: str | None = Cookie(default=None),
):
    payload = {
        "store_audio_default": store_audio_default == "true",
        "store_transcript_default": store_transcript_default == "true",
        "retention_days_transcripts": retention_days_transcripts,
        "retention_days_summaries": retention_days_summaries,
        "retention_days_vision_observations": retention_days_vision_observations,
        "retention_days_vision_snapshots": retention_days_vision_snapshots,
        "auto_purge_enabled": auto_purge_enabled == "true",
    }
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/privacy/policy",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/privacy", status_code=303)


@app.post("/privacy/purge")
async def purge_privacy_now(
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(f"{API_URL}/privacy/purge_now", headers=get_headers(access_token))
    return RedirectResponse("/privacy", status_code=303)


@app.post("/calls/policy")
async def update_call_policy(
    vip_numbers: str = Form(""),
    blocked_numbers: str = Form(""),
    office_hours: str = Form(""),
    unknown_action: str = Form(""),
    scheduling_permission: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload: dict = {}
    if vip_numbers:
        payload["vip_numbers"] = [item.strip() for item in vip_numbers.split(",") if item.strip()]
    if blocked_numbers:
        payload["blocked_numbers"] = [item.strip() for item in blocked_numbers.split(",") if item.strip()]
    if office_hours:
        payload["office_hours"] = json.loads(office_hours)
    if unknown_action:
        payload["unknown_action"] = unknown_action
    if scheduling_permission:
        payload["scheduling_permission"] = scheduling_permission.lower() == "true"
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/calls/policy",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/calls", status_code=303)


@app.get("/approvals", response_class=HTMLResponse)
async def approvals_view(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/approvals/pending", headers=get_headers(access_token))
    approvals = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "approvals.html",
        {"request": request, "approvals": approvals},
    )


@app.get("/trading", response_class=HTMLResponse)
async def trading_view(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        watchlist_res = await client.get(f"{API_URL}/trading/watchlist", headers=get_headers(access_token))
        proposals_res = await client.get(f"{API_URL}/trading/proposals", headers=get_headers(access_token))
        executions_res = await client.get(f"{API_URL}/trading/executions", headers=get_headers(access_token))
        config_res = await client.get(f"{API_URL}/trading/config", headers=get_headers(access_token))
    return templates.TemplateResponse(
        "trading.html",
        {
            "request": request,
            "watchlist": watchlist_res.json() if watchlist_res.status_code == 200 else {"watchlist": []},
            "proposals": proposals_res.json() if proposals_res.status_code == 200 else [],
            "executions": executions_res.json() if executions_res.status_code == 200 else [],
            "config": config_res.json() if config_res.status_code == 200 else None,
        },
    )


@app.post("/trading/proposals/{proposal_id}/request-approval")
async def request_trade_approval(
    proposal_id: str,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/trading/proposals/{proposal_id}/request-approval",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/trading", status_code=303)


@app.post("/trading/config")
async def update_trade_config(
    max_position_size: str = Form(""),
    max_daily_loss: str = Form(""),
    max_trades_per_day: str = Form(""),
    instrument_whitelist: str = Form(""),
    paper_trading_enabled: str = Form("true"),
    access_token: str | None = Cookie(default=None),
):
    payload: dict[str, object] = {"paper_trading_enabled": paper_trading_enabled.lower() == "true"}
    if max_position_size:
        payload["max_position_size"] = float(max_position_size)
    if max_daily_loss:
        payload["max_daily_loss"] = float(max_daily_loss)
    if max_trades_per_day:
        payload["max_trades_per_day"] = int(max_trades_per_day)
    if instrument_whitelist:
        payload["instrument_whitelist"] = [item.strip() for item in instrument_whitelist.split(",") if item.strip()]
    async with httpx.AsyncClient() as client:
        await client.patch(
            f"{API_URL}/trading/config",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/trading", status_code=303)


@app.get("/tones", response_class=HTMLResponse)
async def tones_view(
    request: Request,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/tones", headers=get_headers(access_token))
    tones = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "tones.html",
        {"request": request, "tones": tones, "preview": None},
    )


@app.post("/tones", response_class=HTMLResponse)
async def create_tone(
    request: Request,
    name: str = Form(...),
    rules_json: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/tones",
            json={"name": name, "rules_json": json.loads(rules_json)},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/tones", status_code=303)


@app.post("/tones/preview", response_class=HTMLResponse)
async def preview_tone(
    request: Request,
    text: str = Form(...),
    tone_profile_id: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    payload = {"text": text}
    if tone_profile_id:
        payload["tone_profile_id"] = int(tone_profile_id)
    async with httpx.AsyncClient() as client:
        res = await client.post(
            f"{API_URL}/tones/preview",
            json=payload,
            headers=get_headers(access_token),
        )
        tones_res = await client.get(f"{API_URL}/tones", headers=get_headers(access_token))
    tones = tones_res.json() if tones_res.status_code == 200 else []
    preview = res.json() if res.status_code == 200 else None
    return templates.TemplateResponse(
        "tones.html",
        {"request": request, "tones": tones, "preview": preview},
    )


@app.post("/approvals/{approval_id}/approve")
async def approve_request(
    approval_id: str,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/approvals/{approval_id}/approve",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/approvals", status_code=303)


@app.post("/approvals/{approval_id}/reject")
async def reject_request(
    approval_id: str,
    reason: str = Form(""),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/approvals/{approval_id}/reject",
            json={"reason": reason or None},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/approvals", status_code=303)


@app.post("/calls")
async def create_call(
    to_number: str = Form(...),
    caller_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.post(
            f"{API_URL}/calls",
            json={"to_number": to_number, "caller_id": caller_id},
            headers=get_headers(access_token),
        )
    if res.status_code != 200:
        return RedirectResponse("/calls", status_code=303)
    payload = res.json()
    redirect = RedirectResponse(
        f"/calls?call_id={payload['id']}&confirmation_token={payload.get('confirmation_token','')}",
        status_code=303,
    )
    return redirect


@app.post("/calls/start")
async def start_call(
    call_id: str = Form(...),
    confirmation_token: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/calls/{call_id}/start",
            json={"confirmation_token": confirmation_token},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/calls", status_code=303)


@app.post("/calls/{call_id}/status")
async def refresh_call_status(
    call_id: str,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.get(
            f"{API_URL}/calls/{call_id}/status",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/calls", status_code=303)


@app.post("/calls/{call_id}/transcript")
async def fetch_call_transcript(
    call_id: str,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.get(
            f"{API_URL}/calls/{call_id}/transcript",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/calls", status_code=303)


@app.post("/calls/{call_id}/summary")
async def fetch_call_summary(
    call_id: str,
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.get(
            f"{API_URL}/calls/{call_id}/summary",
            headers=get_headers(access_token),
        )
    return RedirectResponse("/calls", status_code=303)


@app.post("/email/drafts")
async def create_email_draft(
    to: str = Form(...),
    subject: str = Form(...),
    body: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.post(
            f"{API_URL}/email/drafts",
            json={"to": [to], "subject": subject, "body": body},
            headers=get_headers(access_token),
        )
    if res.status_code != 200:
        return RedirectResponse("/email", status_code=303)
    payload = res.json()
    redirect = RedirectResponse(
        f"/email?draft_id={payload['id']}&confirmation_token={payload.get('confirmation_token','')}",
        status_code=303,
    )
    return redirect


@app.post("/email/drafts/send")
async def send_email_draft(
    draft_id: str = Form(...),
    confirmation_token: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/email/drafts/{draft_id}/send",
            json={"confirmation_token": confirmation_token},
            headers=get_headers(access_token),
        )
    return RedirectResponse("/email", status_code=303)


@app.get("/calendar", response_class=HTMLResponse)
async def calendar_view(request: Request, access_token: str | None = Cookie(default=None)):
    now = datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    async with httpx.AsyncClient() as client:
        res = await client.get(
            f"{API_URL}/calendar/events",
            params={"from": start.isoformat() + "Z", "to": end.isoformat() + "Z"},
            headers=get_headers(access_token),
        )
    events = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "calendar.html",
        {"request": request, "events": events, "from": start, "to": end, "slots": []},
    )


@app.post("/calendar/propose", response_class=HTMLResponse)
async def calendar_propose(
    request: Request,
    duration: int = Form(...),
    window_start: str = Form(...),
    window_end: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    async with httpx.AsyncClient() as client:
        res = await client.get(
            f"{API_URL}/calendar/free",
            params={"duration": duration, "from": window_start, "to": window_end},
            headers=get_headers(access_token),
        )
    slots = res.json().get("slots", []) if res.status_code == 200 else []
    return templates.TemplateResponse(
        "calendar.html",
        {
            "request": request,
            "events": [],
            "from": window_start,
            "to": window_end,
            "slots": slots,
        },
    )


@app.get("/smalltalk", response_class=HTMLResponse)
async def smalltalk_view(request: Request, access_token: str | None = Cookie(default=None)):
    async with httpx.AsyncClient() as client:
        res = await client.get(f"{API_URL}/smalltalk/history", headers=get_headers(access_token))
    logs = res.json() if res.status_code == 200 else []
    return templates.TemplateResponse(
        "smalltalk.html",
        {"request": request, "logs": logs},
    )

@app.get("/scenes", response_class=HTMLResponse)
async def scenes_view(request: Request):
    return templates.TemplateResponse("scenes.html", {"request": request})


@app.post("/scenes/activate")
async def activate_scene(
    scene: str = Form(...),
    confirmed: str | None = Form(None),
    access_token: str | None = Cookie(default=None),
):
    payload = {"scene": scene, "confirmed": confirmed == "on"}
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/scenes/activate",
            json=payload,
            headers=get_headers(access_token),
        )
    return RedirectResponse("/scenes", status_code=303)


async def _desk_context(request: Request, access_token: str | None) -> dict:
    token = _resolve_token(request, access_token)
    headers = get_headers(token)
    async with httpx.AsyncClient() as client:
        cards_res, approvals_res, timeline_res, projects_res, patches_res, scenes_res = await asyncio.gather(
            client.get(f"{API_URL}/hud/cards", headers=headers),
            client.get(f"{API_URL}/approvals", headers=headers),
            client.get(f"{API_URL}/planning/today", headers=headers),
            client.get(f"{API_URL}/dev/projects", headers=headers),
            client.get(f"{API_URL}/dev/patches", headers=headers),
            client.get(f"{API_URL}/smarthome/scenes", headers=headers),
        )

    cards = cards_res.json() if cards_res.status_code == 200 else []
    approvals = approvals_res.json() if approvals_res.status_code == 200 else []
    timeline = timeline_res.json() if timeline_res.status_code == 200 else {"events": [], "questions": []}
    projects = projects_res.json() if projects_res.status_code == 200 else []
    patches = patches_res.json() if patches_res.status_code == 200 else []
    scenes = scenes_res.json() if scenes_res.status_code == 200 else []

    timeline_warning = None
    if timeline_res.status_code == 404:
        timeline_warning = "Connect calendar + location to see leave times."
    elif timeline_res.status_code >= 500:
        timeline_warning = "Timeline unavailable right now."

    scenes_warning = None
    if scenes_res.status_code == 404:
        scenes_warning = "Home Assistant not connected."
    elif scenes_res.status_code >= 500:
        scenes_warning = "Scenes unavailable right now."

    return {
        "token": token,
        "cards": cards,
        "approvals": approvals,
        "timeline": timeline,
        "projects": projects,
        "patches": patches,
        "scenes": scenes,
        "timeline_warning": timeline_warning,
        "scenes_warning": scenes_warning,
    }


@app.get("/desk", response_class=HTMLResponse)
async def desk_surface(request: Request, access_token: str | None = Cookie(default=None)):
    context = await _desk_context(request, access_token)
    return templates.TemplateResponse(
        "desk.html",
        {
            "request": request,
            "api_url": API_URL,
            **context,
        },
    )


@app.get("/desk/partials/cards", response_class=HTMLResponse)
async def desk_cards_partial(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    headers = get_headers(token)
    async with httpx.AsyncClient() as client:
        cards_res, approvals_res = await asyncio.gather(
            client.get(f"{API_URL}/hud/cards", headers=headers),
            client.get(f"{API_URL}/approvals", headers=headers),
        )
    cards = cards_res.json() if cards_res.status_code == 200 else []
    approvals = approvals_res.json() if approvals_res.status_code == 200 else []
    return templates.TemplateResponse(
        "desk_cards.html",
        {
            "request": request,
            "cards": cards,
            "approvals": approvals,
        },
    )


@app.get("/desk/partials/timeline", response_class=HTMLResponse)
async def desk_timeline_partial(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    headers = get_headers(token)
    async with httpx.AsyncClient() as client:
        timeline_res = await client.get(f"{API_URL}/planning/today", headers=headers)
    timeline = timeline_res.json() if timeline_res.status_code == 200 else {"events": [], "questions": []}
    timeline_warning = None
    if timeline_res.status_code == 404:
        timeline_warning = "Connect calendar + location to see leave times."
    elif timeline_res.status_code >= 500:
        timeline_warning = "Timeline unavailable right now."
    return templates.TemplateResponse(
        "desk_timeline.html",
        {
            "request": request,
            "timeline": timeline,
            "timeline_warning": timeline_warning,
        },
    )


@app.get("/desk/partials/dev", response_class=HTMLResponse)
async def desk_dev_partial(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    headers = get_headers(token)
    async with httpx.AsyncClient() as client:
        projects_res, patches_res = await asyncio.gather(
            client.get(f"{API_URL}/dev/projects", headers=headers),
            client.get(f"{API_URL}/dev/patches", headers=headers),
        )
    projects = projects_res.json() if projects_res.status_code == 200 else []
    patches = patches_res.json() if patches_res.status_code == 200 else []
    return templates.TemplateResponse(
        "desk_dev.html",
        {
            "request": request,
            "projects": projects,
            "patches": patches,
        },
    )


@app.get("/desk/partials/actions", response_class=HTMLResponse)
async def desk_actions_partial(request: Request, access_token: str | None = Cookie(default=None)):
    token = _resolve_token(request, access_token)
    headers = get_headers(token)
    async with httpx.AsyncClient() as client:
        scenes_res = await client.get(f"{API_URL}/smarthome/scenes", headers=headers)
    scenes = scenes_res.json() if scenes_res.status_code == 200 else []
    scenes_warning = None
    if scenes_res.status_code == 404:
        scenes_warning = "Home Assistant not connected."
    elif scenes_res.status_code >= 500:
        scenes_warning = "Scenes unavailable right now."
    return templates.TemplateResponse(
        "desk_actions.html",
        {
            "request": request,
            "scenes": scenes,
            "scenes_warning": scenes_warning,
        },
    )




@app.get("/desk/pointer/state")
async def desk_pointer_state(request: Request, access_token: str | None = Cookie(default=None)):
    url = _deskcam_url("/pointer/state")
    if not url:
        return {"enabled": False, "active": False, "tap": False}
    token = _resolve_token(request, access_token)
    headers = {"X-Device-Token": token} if token else None
    async with httpx.AsyncClient(timeout=3.0) as client:
        res = await client.get(url, headers=headers)
    if res.status_code != 200:
        return {"enabled": False, "active": False, "tap": False}
    return res.json()


@app.get("/desk/calibration", response_class=HTMLResponse)
async def desk_calibration(request: Request, access_token: str | None = Cookie(default=None)):
    calibration = {"x_min": 0.0, "y_min": 0.0, "x_max": 1.0, "y_max": 1.0, "enabled": False}
    url = _deskcam_url("/pointer/calibration")
    if url:
        token = _resolve_token(request, access_token)
        headers = {"X-Device-Token": token} if token else None
        async with httpx.AsyncClient(timeout=5.0) as client:
            res = await client.get(url, headers=headers)
        if res.status_code == 200:
            calibration.update(res.json())
    return templates.TemplateResponse(
        "desk_calibration.html",
        {
            "request": request,
            "calibration": calibration,
            "deskcam_configured": bool(url),
        },
    )


@app.post("/desk/calibration")
async def update_desk_calibration(
    request: Request,
    x_min: float = Form(...),
    y_min: float = Form(...),
    x_max: float = Form(...),
    y_max: float = Form(...),
    access_token: str | None = Cookie(default=None),
):
    url = _deskcam_url("/pointer/calibration")
    calibration = {"x_min": x_min, "y_min": y_min, "x_max": x_max, "y_max": y_max, "enabled": False}
    message = "Deskcam not configured; saved locally only."
    if url:
        token = _resolve_token(request, access_token)
        headers = {"X-Device-Token": token} if token else None
        async with httpx.AsyncClient(timeout=5.0) as client:
            res = await client.post(url, headers=headers, json=calibration)
        if res.status_code == 200:
            calibration.update(res.json())
            message = "Calibration updated."
        else:
            message = "Deskcam rejected calibration update."
    return templates.TemplateResponse(
        "desk_calibration.html",
        {
            "request": request,
            "calibration": calibration,
            "deskcam_configured": bool(url),
            "message": message,
        },
    )


@app.post("/desk/scene")
async def desk_trigger_scene(
    request: Request,
    entity_id: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/smarthome/scene",
            json={"entity_id": entity_id},
            headers=get_headers(token),
        )
    return RedirectResponse(request.headers.get("referer", "/desk"), status_code=303)


@app.post("/desk/action")
async def desk_quick_action(
    request: Request,
    command: str = Form(...),
    access_token: str | None = Cookie(default=None),
):
    token = _resolve_token(request, access_token)
    async with httpx.AsyncClient() as client:
        await client.post(
            f"{API_URL}/assistant-command",
            json={"text": command},
            headers=get_headers(token),
        )
    return RedirectResponse(request.headers.get("referer", "/desk"), status_code=303)
