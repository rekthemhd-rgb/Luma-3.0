from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import approvals, dev_copilot, models
from libs.core.schemas import (
    DevPatchCreate,
    DevPatchRead,
    DevPlanRead,
    DevPlanRequest,
    DevProjectCreate,
    DevProjectRead,
    DevRunRequest,
    DevRunRead,
    DevRunResult,
)

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/dev", tags=["dev"])


@router.post("/projects", response_model=DevProjectRead)
def create_project(
    payload: DevProjectCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    project = models.DevProject(
        name=payload.name,
        repo_url_or_path=payload.repo_url_or_path,
        stack=payload.stack,
        goals=payload.goals,
        tasks=payload.tasks,
        created_at=datetime.utcnow(),
        updated_at=datetime.utcnow(),
    )
    session.add(project)
    session.flush()
    return DevProjectRead.model_validate(project)


@router.get("/projects", response_model=list[DevProjectRead])
def list_projects(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    projects = session.query(models.DevProject).order_by(models.DevProject.created_at.desc()).all()
    return [DevProjectRead.model_validate(project) for project in projects]


@router.post("/projects/{project_id}/plan", response_model=DevPlanRead)
def create_plan(
    project_id: int,
    payload: DevPlanRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    project = session.get(models.DevProject, project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    architecture_md = _build_architecture(payload.goals, project.stack)
    tickets = _build_tickets(payload.goals)
    plan = models.DevPlan(
        project_id=project.id,
        architecture_md=architecture_md,
        tickets_json=tickets,
        created_at=datetime.utcnow(),
    )
    project.tasks = tickets
    project.updated_at = datetime.utcnow()
    session.add(plan)
    session.add(project)
    session.flush()
    return DevPlanRead.model_validate(plan)


@router.post("/patch", response_model=DevPatchRead)
def create_patch(
    payload: DevPatchCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    project = session.get(models.DevProject, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    patch = models.DevPatch(
        project_id=payload.project_id,
        files_json=payload.files,
        diff=payload.diff,
        status=models.DevPatchStatus.PENDING,
        created_at=datetime.utcnow(),
    )
    session.add(patch)
    session.flush()
    return DevPatchRead.model_validate(patch)


@router.get("/patches", response_model=list[DevPatchRead])
def list_patches(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    patches = session.query(models.DevPatch).order_by(models.DevPatch.created_at.desc()).all()
    return [DevPatchRead.model_validate(patch) for patch in patches]


@router.post("/patches/{patch_id}/apply", response_model=DevPatchRead)
def apply_patch(
    patch_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    patch = session.get(models.DevPatch, patch_id)
    if not patch:
        raise HTTPException(status_code=404, detail="Patch not found")
    patch.status = models.DevPatchStatus.APPLIED
    session.add(patch)
    return DevPatchRead.model_validate(patch)


@router.post("/run", response_model=DevRunResult)
def run_command(
    payload: DevRunRequest,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    try:
        normalized = dev_copilot.validate_command(payload.command)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Command not allowlisted") from exc
    if dev_copilot.requires_approval(normalized):
        approval = models.ApprovalRequest(
            user_id=user.id,
            action_type="dev_run",
            action_payload_json=approvals.redact_payload({"command": normalized}),
            summary_md=f"Run command: `{normalized}`",
        )
        session.add(approval)
        session.flush()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"approval_id": approval.id, "message": "Approval required to run command"},
        )
    result = dev_copilot.run_command(normalized)
    run = _record_run(session, user, None, result)
    return DevRunResult.model_validate(run)


@router.get("/runs", response_model=list[DevRunRead])
def list_runs(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    runs = (
        session.query(models.DevRun)
        .filter(models.DevRun.user_id == user.id)
        .order_by(models.DevRun.created_at.desc())
        .all()
    )
    return [DevRunRead.model_validate(run) for run in runs]


@router.get("/runs/{run_id}", response_model=DevRunRead)
def get_run(
    run_id: int,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    run = (
        session.query(models.DevRun)
        .filter(models.DevRun.id == run_id, models.DevRun.user_id == user.id)
        .first()
    )
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return DevRunRead.model_validate(run)


def _record_run(
    session: Session,
    user: models.User,
    approval_id: int | None,
    result: dev_copilot.CommandResult,
) -> models.DevRun:
    run = models.DevRun(
        user_id=user.id,
        approval_id=approval_id,
        command=result.command,
        stdout=result.stdout,
        stderr=result.stderr,
        exit_code=result.exit_code,
        created_at=datetime.utcnow(),
    )
    session.add(run)
    session.flush()
    return run


def _build_architecture(goals: list[str], stack: str | None) -> str:
    stack_line = f"- Stack: {stack}" if stack else "- Stack: Not specified"
    goals_lines = "\n".join([f"- Goal: {goal}" for goal in goals])
    return "\n".join(
        [
            "# Proposed Architecture",
            stack_line,
            "## Goals",
            goals_lines or "- No goals provided.",
            "## Modules",
            "- API layer for dev copilot endpoints.",
            "- Persistence for projects, plans, patches, and approvals.",
            "- Sandbox runner with allowlisted commands.",
        ]
    )


def _build_tickets(goals: list[str]) -> list[dict]:
    tickets = []
    for idx, goal in enumerate(goals, start=1):
        tickets.append(
            {
                "id": f"DEV-{idx}",
                "title": goal,
                "status": "proposed",
            }
        )
    if not tickets:
        tickets.append(
            {
                "id": "DEV-1",
                "title": "Define goals for this project",
                "status": "proposed",
            }
        )
    return tickets
