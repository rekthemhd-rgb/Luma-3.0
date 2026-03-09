import base64
import os
import sys

os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")
os.environ.setdefault("EVENTS_STREAM_BACKEND", "memory")
os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_conftest.db")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

API_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(API_DIR, "..", ".."))
for path in [ROOT_DIR, API_DIR]:
    if path not in sys.path:
        sys.path.insert(0, path)

import pytest

from app import rate_limit as rate_limit_module
from app.rate_limit import reset_rate_limiter
from libs.core.database import Base, engine


@pytest.fixture(autouse=True)
def _reset_rate_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_BACKEND", "memory")
    rate_limit_module._rate_limiter = None
    reset_rate_limiter()
    yield
    rate_limit_module._rate_limiter = None
    reset_rate_limiter()


@pytest.fixture(autouse=True)
def _reset_sqlite_schema_per_test() -> None:
    db_url = os.getenv("DATABASE_URL", "")
    if db_url.startswith("sqlite"):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
    yield

