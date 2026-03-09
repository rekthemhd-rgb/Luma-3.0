import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_tasks_auth.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.security import create_access_token, hash_password


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _seed_owner() -> str:
    with get_session() as session:
        user = models.User(
            email="owner@example.com",
            hashed_password=hash_password("owner"),
            role=models.UserRole.OWNER,
        )
        session.add(user)
        session.flush()
        task = models.Task(name="Demo", description="Demo task")
        session.add(task)
        token = create_access_token(user.email, user.role)
    return token


def test_tasks_require_owner_or_operator() -> None:
    _reset_db()
    token = _seed_owner()
    client = TestClient(app)

    response = client.get("/tasks")
    assert response.status_code == 401

    response = client.get("/tasks", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200

