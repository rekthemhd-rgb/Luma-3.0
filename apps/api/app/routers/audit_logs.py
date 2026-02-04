from __future__ import annotations

import re

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import AuditLogRead

from ..deps import get_db, require_roles

router = APIRouter(prefix="/audit-logs", tags=["audit-logs"])

TOKEN_PATTERN = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\\-_=\\.]+")
GENERIC_TOKEN_PATTERN = re.compile(r"(?i)(access_token|refresh_token|token)=?[^\\s]+")


def _redact(text: str) -> str:
    if not text:
        return text
    redacted = TOKEN_PATTERN.sub(r"\\1[REDACTED]", text)
    return GENERIC_TOKEN_PATTERN.sub(r"\\1=[REDACTED]", redacted)


@router.get("", response_model=list[AuditLogRead])
def list_audit_logs(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    logs = session.query(models.AuditLog).order_by(models.AuditLog.created_at.desc()).all()
    for log in logs:
        log.action = _redact(log.action)
        log.path = _redact(log.path)
    return logs
