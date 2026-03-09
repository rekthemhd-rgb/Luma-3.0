import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_rate_limit.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")

from fastapi.testclient import TestClient

from app.main import app
from app.rate_limit import reset_rate_limiter
from app import rate_limit as rate_limit_module
from app.deps import _hash_device_token
from libs.core import models
from libs.core.database import Base, engine, get_session
from libs.core.security import hash_password
from redis.exceptions import RedisError


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _seed_device_token(raw_token: str, scopes: list[str]) -> None:
    with get_session() as session:
        user = models.User(
            email="device-owner@example.com",
            hashed_password=hash_password("password"),
            role=models.UserRole.OWNER,
        )
        session.add(user)
        session.flush()
        device = models.Device(
            user_id=user.id,
            name="Test Device",
            device_type="cli",
        )
        session.add(device)
        session.flush()
        token = models.DeviceToken(
            device_id=device.id,
            token_hash=_hash_device_token(raw_token),
            scopes=scopes,
        )
        session.add(token)


def test_rate_limit_auth_endpoints() -> None:
    reset_rate_limiter()
    _reset_db()
    client = TestClient(app)

    for _ in range(10):
        response = client.post(
            "/auth/login",
            data={"username": "nobody@example.com", "password": "bad"},
        )
        assert response.status_code == 401

    response = client.post(
        "/auth/login",
        data={"username": "nobody@example.com", "password": "bad"},
    )
    assert response.status_code == 429
    assert response.headers.get("Retry-After")


def test_rate_limit_assistant_command() -> None:
    reset_rate_limiter()
    _reset_db()
    raw_token = "device-token-1"
    _seed_device_token(raw_token, ["voice:write"])
    client = TestClient(app)

    for _ in range(30):
        response = client.post(
            "/assistant/command",
            json={"text": "hello", "push_to_talk": True},
            headers={"X-Device-Token": raw_token},
        )
        assert response.status_code == 200

    response = client.post(
        "/assistant/command",
        json={"text": "hello", "push_to_talk": True},
        headers={"X-Device-Token": raw_token},
    )
    assert response.status_code == 429
    assert response.headers.get("Retry-After")


def test_rate_limit_events_stream() -> None:
    reset_rate_limiter()
    _reset_db()
    raw_token = "device-token-events"
    _seed_device_token(raw_token, ["events:read"])
    client = TestClient(app)

    for _ in range(120):
        with client.stream("GET", "/events", headers={"X-Device-Token": raw_token}) as response:
            assert response.status_code == 200

    response = client.get("/events", headers={"X-Device-Token": raw_token})
    assert response.status_code == 429
    assert response.headers.get("Retry-After")


def test_rate_limit_fail_closed_on_redis_error(monkeypatch) -> None:
    reset_rate_limiter()
    _reset_db()
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    rate_limit_module._rate_limiter = None

    def _raise_redis_error(self):
        raise RedisError("redis down")

    monkeypatch.setattr(rate_limit_module.RateLimiter, "_get_redis", _raise_redis_error)

    client = TestClient(app)
    response = client.post(
        "/auth/login",
        data={"username": "nobody@example.com", "password": "bad"},
    )
    assert response.status_code == 503
    assert response.json()["error_code"] == "rate_limiter_unavailable"

    response = client.post(
        "/assistant/command",
        json={"text": "hello", "push_to_talk": True},
        headers={"X-Device-Token": "missing-token"},
    )
    assert response.status_code == 503
    assert response.json()["error_code"] == "rate_limiter_unavailable"


def test_rate_limit_redis_error_allows_non_critical_routes(monkeypatch) -> None:
    reset_rate_limiter()
    _reset_db()
    raw_token = "device-token-events"
    _seed_device_token(raw_token, ["events:read"])
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "redis")
    rate_limit_module._rate_limiter = None

    def _raise_redis_error(self):
        raise RedisError("redis down")

    monkeypatch.setattr(rate_limit_module.RateLimiter, "_get_redis", _raise_redis_error)

    client = TestClient(app)
    with client.stream("GET", "/events", headers={"X-Device-Token": raw_token}) as response:
        assert response.status_code == 200

