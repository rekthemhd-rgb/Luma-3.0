from __future__ import annotations

import os
from datetime import datetime, timedelta

from jose import JWTError, jwt
from passlib.context import CryptContext

from .models import UserRole

DEFAULT_HASH_SCHEME = os.getenv("PASSWORD_HASH_SCHEME", "bcrypt")
pwd_context = CryptContext(schemes=[DEFAULT_HASH_SCHEME], deprecated="auto")

JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret")
JWT_ALGORITHM = "HS256"
JWT_EXPIRE_MINUTES = int(os.getenv("JWT_EXPIRE_MINUTES", "60"))


BCRYPT_PASSWORD_LIMIT = 72


def _uses_bcrypt() -> bool:
    return pwd_context.schemes()[0].startswith("bcrypt")


def _trim_password(password: str) -> str:
    if not _uses_bcrypt():
        return password
    password_bytes = password.encode("utf-8")
    if len(password_bytes) <= BCRYPT_PASSWORD_LIMIT:
        return password
    return password_bytes[:BCRYPT_PASSWORD_LIMIT].decode("utf-8", errors="ignore")


def hash_password(password: str) -> str:
    return pwd_context.hash(_trim_password(password))


def verify_password(password: str, hashed: str) -> bool:
    return pwd_context.verify(_trim_password(password), hashed)


def create_access_token(subject: str, role: UserRole) -> str:
    expires_delta = timedelta(minutes=JWT_EXPIRE_MINUTES)
    to_encode = {"sub": subject, "role": role.value, "exp": datetime.utcnow() + expires_delta}
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except JWTError as exc:
        raise ValueError("Invalid token") from exc
