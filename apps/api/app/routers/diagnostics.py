from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from libs.core import models

from ..deps import get_current_user, get_db
from ..diagnostics import build_diagnostics

router = APIRouter(tags=["diagnostics"])


@router.get("/diagnostics")
def diagnostics(
    session: Session = Depends(get_db),
    user: models.User = Depends(get_current_user),
):
    return build_diagnostics(session, user)
