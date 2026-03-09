from __future__ import annotations

import os
import time
from ipaddress import ip_address

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.schemas import AdminSqlRequest, AdminSqlResponse

from ..deps import get_current_user, get_db

router = APIRouter(prefix="/admin", tags=["admin"])

MAX_ROWS = 200


def _is_enabled() -> bool:
    return os.getenv("JARVIS_SQL_EXPLORER_ENABLED", "false").lower() == "true"


def _is_select_query(query: str) -> bool:
    stripped = query.strip().rstrip(";")
    lowered = stripped.lower()
    if ";" in lowered:
        return False
    if not (lowered.startswith("select") or lowered.startswith("with")):
        return False
    forbidden = {"insert", "update", "delete", "drop", "alter", "truncate", "create", "grant", "revoke", "vacuum"}
    if any(keyword in lowered for keyword in forbidden):
        return False
    if lowered.startswith("with") and "select" not in lowered:
        return False
    return True


def _exposure_warning(request: Request) -> str | None:
    if not request.client or not request.client.host:
        return "SQL explorer should be exposed only behind a VPN."
    try:
        addr = ip_address(request.client.host)
    except ValueError:
        return "SQL explorer should be exposed only behind a VPN."
    if addr.is_loopback or addr.is_private:
        return None
    return "SQL explorer should be exposed only behind a VPN."


@router.post("/sql", response_model=AdminSqlResponse)
def run_sql(
    payload: AdminSqlRequest,
    request: Request,
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    if not _is_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="SQL explorer disabled")
    if user.role != models.UserRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner role required")
    if not _is_select_query(payload.query):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only SELECT queries are allowed")

    start = time.monotonic()
    result = session.execute(text(payload.query))
    rows = result.fetchmany(MAX_ROWS)
    duration_ms = (time.monotonic() - start) * 1000.0
    columns = list(result.keys())
    data_rows = [dict(zip(columns, row)) for row in rows]
    warning = _exposure_warning(request)
    return AdminSqlResponse(
        columns=columns,
        rows=data_rows,
        duration_ms=duration_ms,
        warning=warning,
    )

