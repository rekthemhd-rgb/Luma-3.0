from __future__ import annotations

import os

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from libs.core import models
from libs.core.database import get_session
from libs.core.schemas import UserCreate, UserRead
from libs.core.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])


def get_db() -> Session:
    with get_session() as session:
        yield session


@router.post("/login")
def login(form_data: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_db)):
    user = session.query(models.User).filter(models.User.email == form_data.username).first()
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    token = create_access_token(user.email, user.role)
    return {"access_token": token, "token_type": "bearer"}


@router.post("/register", response_model=UserRead)
def register(payload: UserCreate, session: Session = Depends(get_db)):
    existing = session.query(models.User).filter(models.User.email == payload.email).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    user = models.User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        role=payload.role,
    )
    session.add(user)
    session.flush()
    return user


def ensure_default_owner(session: Session) -> None:
    email = os.getenv("DEFAULT_OWNER_EMAIL", "owner@example.com")
    password = os.getenv("DEFAULT_OWNER_PASSWORD", "owner")
    existing = session.query(models.User).filter(models.User.email == email).first()
    if existing:
        return
    user = models.User(
        email=email,
        hashed_password=hash_password(password),
        role=models.UserRole.OWNER,
    )
    session.add(user)
    try:
        session.flush()
    except IntegrityError:
        # Another concurrent startup may have created the same default owner.
        session.rollback()
