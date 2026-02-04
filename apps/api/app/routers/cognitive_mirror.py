from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from libs.core import cognitive_mirror, models
from libs.core.schemas import CognitiveMirrorReport, CognitiveMirrorMetric

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/mirror", tags=["mirror"])


@router.get("/weekly", response_model=CognitiveMirrorReport)
def weekly_reflection(
    days: int = Query(7, ge=1, le=30),
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    report = cognitive_mirror.generate_weekly_report(session, user.id, days=days)
    return CognitiveMirrorReport(
        summary_md=report.summary_md,
        metrics=[
            CognitiveMirrorMetric(label=metric.label, value=metric.value) for metric in report.metrics
        ],
        examples=report.examples,
    )
