from __future__ import annotations

from datetime import datetime

from . import models


def build_acceptance_criteria(text: str) -> str:
    cleaned = text.strip().rstrip(".")
    return (
        "# Acceptance Criteria\n"
        f"- Jarvis captures the request: \"{cleaned}.\"\n"
        "- The improvement request is clarified into actionable requirements.\n"
        "- Dev tickets include clear scope, non-goals, and measurable outcomes.\n"
        "- Patch plan outlines the files/components to change.\n"
        "- Patch set includes code diff and test evidence.\n"
    )


def build_dod_checklist() -> str:
    return (
        "# Definition of Done\n"
        "- [ ] Acceptance criteria satisfied\n"
        "- [ ] Tests added/updated\n"
        "- [ ] Manual validation steps documented\n"
        "- [ ] Patch diff reviewed\n"
        "- [ ] Status updated to complete\n"
    )


def build_patch_plan(title: str) -> dict:
    return {
        "generated_at": datetime.utcnow().isoformat(),
        "summary": f"Plan for {title}",
        "steps": [
            "Review current behavior and data model.",
            "Implement API handlers and persistence.",
            "Update UI surfaces for inbox, tickets, patches.",
            "Add or update tests.",
        ],
    }


def seed_ticket_from_request(
    session,
    request: models.ImprovementRequest,
    title: str | None = None,
    acceptance_criteria_md: str | None = None,
) -> models.DevTicket:
    ticket = models.DevTicket(
        improvement_id=request.id,
        title=title or _default_title(request.text),
        acceptance_criteria_md=acceptance_criteria_md or build_acceptance_criteria(request.text),
        dod_checklist_md=build_dod_checklist(),
        status=models.DevTicketStatus.OPEN,
    )
    session.add(ticket)
    request.status = models.ImprovementRequestStatus.CLARIFIED
    request.updated_at = datetime.utcnow()
    session.add(request)
    session.flush()
    return ticket


def _default_title(text: str) -> str:
    cleaned = text.strip().splitlines()[0].strip()
    return cleaned[:120] if cleaned else "Jarvis improvement request"

