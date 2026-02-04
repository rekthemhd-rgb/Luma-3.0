from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.research import WebFetcher, run_research
from libs.core.schemas import ResearchReportCreate, ResearchReportRead

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/research", tags=["research"])


def get_fetcher() -> WebFetcher:
    return WebFetcher()


@router.post("", response_model=ResearchReportRead)
def create_research(
    payload: ResearchReportCreate,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
    fetcher: WebFetcher = Depends(get_fetcher),
):
    if not payload.query:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing query")

    task = models.Task(
        name="research_brief",
        description=payload.query,
        goal_type="research_brief",
        goal_payload={"query": payload.query},
        report_md="",
    )
    session.add(task)
    session.flush()

    sources, summary_md = run_research(payload.query, fetcher)
    report = models.ResearchReport(
        task_id=task.id,
        query=payload.query,
        sources_json=[source.__dict__ for source in sources],
        summary_md=summary_md,
    )
    session.add(report)
    session.flush()

    task.report_md = summary_md
    session.add(task)

    session.add(
        models.AuditLog(
            actor_id=user.id,
            action=f"research:{payload.query}",
            path="/research",
            method="POST",
        )
    )

    return report


@router.get("/{report_id}", response_model=ResearchReportRead)
def get_research(report_id: int, session: Session = Depends(get_db)):
    report = session.get(models.ResearchReport, report_id)
    if not report:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    return report
