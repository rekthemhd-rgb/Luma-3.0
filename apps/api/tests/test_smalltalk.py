import os
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_smalltalk.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_smalltalk.db")

from libs.core.smalltalk import build_context, evaluate_social_context


def test_smalltalk_focus_denies():
    context = build_context(
        mode="focus",
        user_preference=True,
        open_critical_tasks=0,
        open_incidents=0,
        last_smalltalk_at=None,
    )
    assert evaluate_social_context(context) == "DENY"


def test_smalltalk_normal_allows():
    context = build_context(
        mode="normal",
        user_preference=True,
        open_critical_tasks=0,
        open_incidents=0,
        last_smalltalk_at=None,
    )
    assert evaluate_social_context(context) == "ALLOW"


def test_smalltalk_cooldown_blocks():
    context = build_context(
        mode="normal",
        user_preference=True,
        open_critical_tasks=0,
        open_incidents=0,
        last_smalltalk_at=datetime.utcnow() - timedelta(minutes=1),
    )
    assert evaluate_social_context(context) == "DENY"
