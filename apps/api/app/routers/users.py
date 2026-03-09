from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from libs.core import autonomy, models
from libs.core.schemas import UserCreate, UserRead
from libs.core.security import hash_password

from ..deps import enforce_kill_switch, get_current_user, get_db, require_roles

router = APIRouter(prefix="/users", tags=["users"])


@router.get("/me", response_model=UserRead)
def read_me(current_user: models.User = Depends(get_current_user)):
    return current_user


@router.get("", response_model=list[UserRead])
def list_users(
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER, models.UserRole.OPERATOR)),
):
    return session.query(models.User).all()


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    session: Session = Depends(get_db),
    _: models.User = Depends(require_roles(models.UserRole.OWNER)),
    __: None = Depends(enforce_kill_switch),
):
    if session.query(models.User).filter(models.User.email == payload.email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already exists")
    user = models.User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        role=payload.role,
    )
    session.add(user)
    session.flush()
    return user


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: int,
    session: Session = Depends(get_db),
    owner: models.User = Depends(require_roles(models.UserRole.OWNER)),
    __: None = Depends(enforce_kill_switch),
):
    user = session.get(models.User, user_id)
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    approval = autonomy.ensure_approved_or_request(
        session,
        owner.id,
        "delete_data",
        {"kind": "user", "user_id": user_id},
        summary_md=f"Delete user {user_id}",
    )
    if approval:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"approval_id": approval.id, "message": "Approval required to delete user"},
        )
    session.delete(user)
    return None
