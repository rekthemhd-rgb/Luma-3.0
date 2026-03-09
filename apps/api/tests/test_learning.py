import os
from datetime import datetime

TEST_DB_PATH = os.path.abspath("./test_learning.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_learning.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session
from libs.core.learning import record_preference_adjustment


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post(
        "/auth/register",
        json={"email": email, "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": email, "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_learning_adjustment_threshold_and_api():
    with TestClient(app) as client:
        headers = _auth_headers(client, "learning@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "learning@example.com").first()
            for _ in range(3):
                record_preference_adjustment(
                    session,
                    user.id,
                    what_changed="email_draft",
                    before="draft",
                    after="approved",
                )
            session.commit()

        res = client.get("/learning/preference-adjustments", headers=headers)
        assert res.status_code == 200
        adjustments = res.json()
        assert adjustments[0]["frequency"] >= 3

        update = client.patch(
            f"/learning/adjustments/{adjustments[0]['id']}",
            headers=headers,
            json={"status": "applied"},
        )
        assert update.status_code == 200
        assert update.json()["status"] == "applied"


def test_draft_diff_updates_behavior_model():
    with TestClient(app) as client:
        headers = _auth_headers(client, "behavior@example.com")
        diff = client.post(
            "/learning/draft-diffs",
            headers=headers,
            json={
                "source": "email",
                "before_text": "Hi Alex, just checking in. Thanks!",
                "after_text": "Hello Alex, following up on the update. Best regards,",
            },
        )
        assert diff.status_code == 201
        tags = diff.json()["change_tags"]
        assert "more_formal" in tags

        behavior = client.get("/learning/behavior", headers=headers)
        assert behavior.status_code == 200
        style = behavior.json()["writing_style_json"]
        assert style["edit_count"] >= 1


def test_behavior_model_reset_is_reversible():
    with TestClient(app) as client:
        headers = _auth_headers(client, "reset@example.com")
        diff = client.post(
            "/learning/draft-diffs",
            headers=headers,
            json={
                "source": "email",
                "before_text": "Hi team, quick note.",
                "after_text": "Hello team, following up with more detail.",
            },
        )
        assert diff.status_code == 201

        behavior = client.get("/learning/behavior", headers=headers)
        assert behavior.status_code == 200
        assert behavior.json()["writing_style_json"]

        reset = client.post("/learning/behavior/reset", headers=headers)
        assert reset.status_code == 200
        payload = reset.json()
        assert payload["writing_style_json"] == {}
        assert payload["common_corrections_json"] == {}


def test_implicit_pattern_learning_endpoints():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-learning@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "implicit-learning@example.com").first()
            key = f"assistant_implicit_pattern:{user.id}:implicit_email_reply"
            policy_key = f"assistant_implicit_policy:{user.id}:implicit_email_reply"
            policy_stats_key = f"assistant_implicit_policy_stats:{user.id}:implicit_email_reply"
            policy_daily_key = f"assistant_implicit_policy_daily:{user.id}:implicit_email_reply"
            stale_policy = session.query(models.Setting).filter(models.Setting.key == policy_key).first()
            if stale_policy:
                session.delete(stale_policy)
            stale_stats = session.query(models.Setting).filter(models.Setting.key == policy_stats_key).first()
            if stale_stats:
                session.delete(stale_stats)
            stale_daily = session.query(models.Setting).filter(models.Setting.key == policy_daily_key).first()
            if stale_daily:
                session.delete(stale_daily)
            existing = session.query(models.Setting).filter(models.Setting.key == key).first()
            if existing:
                existing.value = '{"success":3,"failure":1}'
                session.add(existing)
            else:
                session.add(models.Setting(key=key, value='{"success":3,"failure":1}'))
            session.add(models.Setting(key=policy_stats_key, value='{"ask_forced":2,"off_blocked":1}'))
            today = datetime.utcnow().date().isoformat()
            session.add(models.Setting(key=policy_daily_key, value=f'{{"{today}":{{"ask_forced":2,"off_blocked":1}}}}'))
            session.commit()

        listing = client.get("/learning/implicit-patterns", headers=headers)
        assert listing.status_code == 200
        items = listing.json()
        assert any(item["pattern"] == "implicit_email_reply" for item in items)
        target = next(item for item in items if item["pattern"] == "implicit_email_reply")
        assert target["success"] == 3
        assert target["failure"] == 1
        assert target["bias"] > 0
        assert target["policy"] == "auto"
        assert target["ask_forced"] == 2
        assert target["off_blocked"] == 1
        trend = target.get("policy_trend") or []
        if trend:
            assert isinstance(trend, list)
            assert len(trend) == 7
            today_point = next(item for item in trend if item["date"] == datetime.utcnow().date().isoformat())
            assert today_point["ask_forced"] == 2
            assert today_point["off_blocked"] == 1

        policy = client.post(
            "/learning/implicit-patterns/implicit_email_reply/policy",
            headers=headers,
            json={"policy": "ask"},
        )
        assert policy.status_code == 200
        assert policy.json()["policy"] == "ask"

        listing_with_policy = client.get("/learning/implicit-patterns", headers=headers)
        assert listing_with_policy.status_code == 200
        target_with_policy = next(item for item in listing_with_policy.json() if item["pattern"] == "implicit_email_reply")
        assert target_with_policy["policy"] == "ask"

        reset = client.post("/learning/implicit-patterns/implicit_email_reply/reset", headers=headers)
        assert reset.status_code == 200
        assert reset.json()["status"] == "reset"

        listing_after = client.get("/learning/implicit-patterns", headers=headers)
        assert listing_after.status_code == 200
        target_after = next(item for item in listing_after.json() if item["pattern"] == "implicit_email_reply")
        assert target_after["success"] == 0
        assert target_after["failure"] == 0
        assert target_after["policy"] == "ask"

        reset_stats = client.post("/learning/implicit-patterns/implicit_email_reply/reset-policy-stats", headers=headers)
        assert reset_stats.status_code == 200
        assert reset_stats.json()["status"] == "reset"
        listing_after_stats_reset = client.get("/learning/implicit-patterns", headers=headers)
        assert listing_after_stats_reset.status_code == 200
        target_stats_reset = next(item for item in listing_after_stats_reset.json() if item["pattern"] == "implicit_email_reply")
        assert target_stats_reset["ask_forced"] == 0
        assert target_stats_reset["off_blocked"] == 0


def test_reset_all_implicit_policy_stats_endpoint():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-learning-all@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "implicit-learning-all@example.com").first()
            stats_key = f"assistant_implicit_policy_stats:{user.id}:implicit_email_reply"
            daily_key = f"assistant_implicit_policy_daily:{user.id}:implicit_schedule"
            stats_row = session.query(models.Setting).filter(models.Setting.key == stats_key).first()
            daily_row = session.query(models.Setting).filter(models.Setting.key == daily_key).first()
            if stats_row:
                stats_row.value = '{"ask_forced":4,"off_blocked":2}'
                session.add(stats_row)
            else:
                session.add(
                    models.Setting(
                        key=stats_key,
                        value='{"ask_forced":4,"off_blocked":2}',
                    )
                )
            today = datetime.utcnow().date().isoformat()
            if daily_row:
                daily_row.value = f'{{"{today}":{{"ask_forced":1,"off_blocked":0}}}}'
                session.add(daily_row)
            else:
                session.add(
                    models.Setting(
                        key=daily_key,
                        value=f'{{"{today}":{{"ask_forced":1,"off_blocked":0}}}}',
                    )
                )
            session.commit()

        reset_all = client.post("/learning/implicit-patterns/reset-policy-stats-all", headers=headers)
        assert reset_all.status_code == 200
        assert reset_all.json()["status"] == "reset"
        assert int(reset_all.json().get("removed", 0)) >= 2

        listing = client.get("/learning/implicit-patterns", headers=headers)
        assert listing.status_code == 200
        for item in listing.json():
            assert item["ask_forced"] == 0
            assert item["off_blocked"] == 0


def test_reset_all_implicit_data_endpoint():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-learning-reset-all@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "implicit-learning-reset-all@example.com").first()
            today = datetime.utcnow().date().isoformat()
            seeds = {
                f"assistant_implicit_pattern:{user.id}:implicit_email_reply": '{"success":2,"failure":1}',
                f"assistant_implicit_policy:{user.id}:implicit_email_reply": "ask",
                f"assistant_implicit_policy_stats:{user.id}:implicit_email_reply": '{"ask_forced":3,"off_blocked":1}',
                f"assistant_implicit_policy_daily:{user.id}:implicit_email_reply": f'{{"{today}":{{"ask_forced":1,"off_blocked":0}}}}',
            }
            for key, value in seeds.items():
                row = session.query(models.Setting).filter(models.Setting.key == key).first()
                if row:
                    row.value = value
                    session.add(row)
                else:
                    session.add(models.Setting(key=key, value=value))
            session.commit()

        reset_all = client.post("/learning/implicit-patterns/reset-all", headers=headers)
        assert reset_all.status_code == 200
        assert reset_all.json()["status"] == "reset"
        assert int(reset_all.json().get("removed", 0)) >= 1
        listing = client.get("/learning/implicit-patterns", headers=headers)
        assert listing.status_code == 200
        target = next(item for item in listing.json() if item["pattern"] == "implicit_email_reply")
        assert target["success"] == 0
        assert target["failure"] == 0
        assert target["policy"] == "auto"
        assert target["ask_forced"] == 0
        assert target["off_blocked"] == 0

