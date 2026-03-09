from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import dataclass
from typing import Callable

import redis
from fastapi import Request
from redis import Redis
from redis.exceptions import RedisError
from starlette.responses import JSONResponse, Response

logger = logging.getLogger("jarvis.rate_limit")

_DEFAULT_WINDOW_SECONDS = 60


@dataclass(frozen=True)
class RateLimitRule:
    key_prefix: str
    identifier: str
    limit: int
    window_seconds: int = _DEFAULT_WINDOW_SECONDS


class RateLimiter:
    def __init__(self, backend: str, redis_url: str | None = None) -> None:
        self._backend = backend
        self._redis_url = redis_url
        self._redis: Redis | None = None
        self._memory_store: dict[str, tuple[int, float]] = {}

    def check(self, rule: RateLimitRule) -> tuple[bool, int]:
        if self._backend == "memory":
            return self._check_memory(rule)
        return self._check_redis(rule)

    def reset(self) -> None:
        self._memory_store.clear()

    def _check_memory(self, rule: RateLimitRule) -> tuple[bool, int]:
        now = time.time()
        key = self._build_key(rule)
        count, reset_at = self._memory_store.get(key, (0, now + rule.window_seconds))
        if now >= reset_at:
            count = 0
            reset_at = now + rule.window_seconds
        count += 1
        self._memory_store[key] = (count, reset_at)
        remaining = max(0, int(reset_at - now))
        if count > rule.limit:
            return False, remaining
        return True, remaining

    def _check_redis(self, rule: RateLimitRule) -> tuple[bool, int]:
        try:
            client = self._get_redis()
            key = self._build_key(rule)
            pipe = client.pipeline()
            pipe.incr(key, 1)
            pipe.ttl(key)
            count, ttl = pipe.execute()
            if count == 1:
                client.expire(key, rule.window_seconds)
                ttl = rule.window_seconds
            elif ttl is None or ttl < 0:
                client.expire(key, rule.window_seconds)
                ttl = rule.window_seconds
            retry_after = int(ttl) if ttl is not None else rule.window_seconds
            if count > rule.limit:
                return False, retry_after
            return True, retry_after
        except RedisError as exc:
            logger.warning("Rate limiter redis error: %s", exc)
            raise RateLimiterUnavailable(str(exc)) from exc

    def _get_redis(self) -> Redis:
        if self._redis is None:
            url = self._redis_url or os.getenv("REDIS_URL") or os.getenv("CELERY_BROKER_URL")
            if not url:
                url = "redis://redis:6379/0"
            self._redis = redis.Redis.from_url(url, decode_responses=True)
        return self._redis

    @staticmethod
    def _build_key(rule: RateLimitRule) -> str:
        return f"rate:{rule.key_prefix}:{rule.identifier}"


_rate_limiter: RateLimiter | None = None


class RateLimiterUnavailable(RuntimeError):
    pass


def get_rate_limiter() -> RateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        backend = os.getenv("RATE_LIMIT_BACKEND", "redis").lower()
        _rate_limiter = RateLimiter(backend=backend, redis_url=os.getenv("RATE_LIMIT_REDIS_URL"))
    return _rate_limiter


def reset_rate_limiter() -> None:
    limiter = get_rate_limiter()
    limiter.reset()


def _hash_identifier(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _build_rule(request: Request) -> RateLimitRule | None:
    path = request.url.path
    if path == "/auth/login" and request.method == "POST":
        client_ip = request.headers.get("X-Forwarded-For")
        if client_ip:
            client_ip = client_ip.split(",", 1)[0].strip()
        if not client_ip:
            client_ip = request.client.host if request.client else "unknown"
        return RateLimitRule(
            key_prefix="auth_login",
            identifier=_hash_identifier(client_ip),
            limit=10,
            window_seconds=_DEFAULT_WINDOW_SECONDS,
        )
    if path.startswith("/assistant/command") and request.method == "POST":
        token = request.headers.get("X-Device-Token") or "missing"
        return RateLimitRule(
            key_prefix="assistant_command",
            identifier=_hash_identifier(token),
            limit=30,
            window_seconds=3600,
        )
    if path == "/events" and request.method == "GET":
        token = request.headers.get("X-Device-Token") or "missing"
        return RateLimitRule(
            key_prefix="events",
            identifier=_hash_identifier(token),
            limit=120,
            window_seconds=_DEFAULT_WINDOW_SECONDS,
        )
    if path == "/admin/sql" and request.method == "POST":
        token = request.headers.get("X-Device-Token") or "missing"
        return RateLimitRule(
            key_prefix="admin_sql",
            identifier=_hash_identifier(token),
            limit=10,
            window_seconds=_DEFAULT_WINDOW_SECONDS,
        )
    if path.startswith("/data/"):
        token = request.headers.get("X-Device-Token") or "missing"
        return RateLimitRule(
            key_prefix="data_access",
            identifier=_hash_identifier(token),
            limit=60,
            window_seconds=_DEFAULT_WINDOW_SECONDS,
        )
    return None


async def rate_limit_middleware(
    request: Request,
    call_next: Callable[[Request], Response],
) -> Response:
    rule = _build_rule(request)
    if not rule:
        return await call_next(request)
    try:
        allowed, retry_after = get_rate_limiter().check(rule)
    except RateLimiterUnavailable:
        if request.url.path in {"/assistant/command", "/auth/login"}:
            return JSONResponse(
                {"detail": "Rate limiter unavailable", "error_code": "rate_limiter_unavailable"},
                status_code=503,
            )
        return await call_next(request)
    if not allowed:
        return JSONResponse(
            {"detail": "Rate limit exceeded"},
            status_code=429,
            headers={"Retry-After": str(max(1, retry_after))},
        )
    return await call_next(request)

