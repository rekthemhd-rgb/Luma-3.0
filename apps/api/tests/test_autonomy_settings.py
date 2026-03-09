import os
import json
from datetime import datetime, timedelta

TEST_DB_PATH = os.path.abspath("./test_autonomy_settings.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_autonomy_settings.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import autonomy, models
from libs.core.database import get_session


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "autonomy@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "autonomy@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _set_setting(session, key: str, value: str) -> None:
    row = session.query(models.Setting).filter(models.Setting.key == key).first()
    if row:
        row.value = value
        session.add(row)
        return
    session.add(models.Setting(key=key, value=value))


def test_autonomy_action_policy_deny_blocks_action():
    with TestClient(app) as client:
        headers = _auth_headers(client)

        get_settings = client.get("/autonomy/settings", headers=headers)
        assert get_settings.status_code == 200
        assert "action_policies" in get_settings.json()

        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={"action_policies": {"default": "inherit", "create_followup": "deny"}},
        )
        assert patch.status_code == 200
        assert patch.json()["action_policies"]["create_followup"] == "deny"

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy@example.com").first()
        decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "create_followup",
            {"name": "Max", "days": 3},
            summary_md="Create follow-up for Max",
        )
        assert decision.allowed is False
        assert decision.requires_approval is False
        assert "denied by policy" in (decision.reason or "").lower()
        assert approval is None


def test_autonomy_low_confidence_requires_approval():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy2@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy2@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.9, "ask_first_min": 0.5},
            },
        )
        assert patch.status_code == 200
        assert patch.json()["confidence_thresholds"]["auto_execute_min"] == 0.9

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy2@example.com").first()
        decision, approval = autonomy.check_or_request_approval(
            session,
            user.id,
            "create_followup",
            {"name": "Max", "days": 3},
            summary_md="Create follow-up for Max",
            confidence=0.6,
        )
        assert decision.allowed is False
        assert decision.requires_approval is True
        assert "low confidence" in (decision.reason or "").lower()
        assert approval is not None


def test_autonomy_evaluate_returns_clarification_for_very_low_confidence():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy3@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy3@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.85, "ask_first_min": 0.6},
            },
        )
        assert patch.status_code == 200

        evaluate = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={
                "action_type": "create_followup",
                "payload": {"name": "Max", "days": 3},
                "confidence": 0.4,
                "requires_confirmation": False,
            },
        )
        assert evaluate.status_code == 200
        body = evaluate.json()
        assert body["allowed"] is False
        assert body["requires_approval"] is True
        assert body["needs_clarification"] is True
        assert isinstance(body["clarification_question"], str)
        assert body["clarification_question"]


def test_autonomy_feedback_bias_improves_effective_confidence():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy4@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy4@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.8, "ask_first_min": 0.5},
            },
        )
        assert patch.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy4@example.com").first()
        behavior = session.query(models.UserBehaviorModel).filter(models.UserBehaviorModel.user_id == user.id).first()
        if behavior:
            behavior.response_time_norms_json = {}
            session.add(behavior)

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "autonomy4@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        before = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={
                "action_type": "create_followup",
                "payload": {"name": "Max", "days": 3},
                "confidence": 0.75,
            },
        )
        assert before.status_code == 200
        before_body = before.json()
        assert abs(float(before_body["confidence_bias"])) < 0.0001

        for _ in range(4):
            feedback = client.post(
                "/autonomy/feedback",
                headers=headers,
                json={"action_type": "create_followup", "outcome": "approved"},
            )
            assert feedback.status_code == 200

        after = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={
                "action_type": "create_followup",
                "payload": {"name": "Max", "days": 3},
                "confidence": 0.75,
            },
        )
        assert after.status_code == 200
        after_body = after.json()
        assert after_body["confidence_bias"] > 0
        assert after_body["confidence_effective"] > before_body["confidence_effective"]
        assert after_body["allowed"] is True


def test_autonomy_feedback_bias_decays_with_time():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy5@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy5@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.8, "ask_first_min": 0.5},
            },
        )
        assert patch.status_code == 200

        for _ in range(4):
            feedback = client.post(
                "/autonomy/feedback",
                headers=headers,
                json={"action_type": "create_followup", "outcome": "approved"},
            )
            assert feedback.status_code == 200

        recent = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={"action_type": "create_followup", "payload": {"name": "Max"}, "confidence": 0.75},
        )
        assert recent.status_code == 200
        recent_bias = float(recent.json()["confidence_bias"])

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy5@example.com").first()
        behavior = session.query(models.UserBehaviorModel).filter(models.UserBehaviorModel.user_id == user.id).first()
        norms = behavior.response_time_norms_json or {}
        bucket = norms.get("create_followup") or {}
        bucket["last_feedback_at"] = (datetime.utcnow() - timedelta(days=120)).isoformat() + "Z"
        norms["create_followup"] = bucket
        behavior.response_time_norms_json = norms
        session.add(behavior)

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "autonomy5@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        aged = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={"action_type": "create_followup", "payload": {"name": "Max"}, "confidence": 0.75},
        )
        assert aged.status_code == 200
        aged_bias = float(aged.json()["confidence_bias"])
        assert aged_bias < recent_bias


def test_autonomy_preference_store_time_window_and_style_affect_confidence():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy6@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy6@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.8, "ask_first_min": 0.5},
            },
        )
        assert patch.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy6@example.com").first()
        _set_setting(session, f"profile:{user.id}:decision_style_json", json.dumps({"speed_vs_precision": "precise"}))
        _set_setting(session, f"profile:{user.id}:productivity_pattern_json", json.dumps({"sharpest_time": "morning"}))

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "autonomy6@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        evaluate = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={
                "action_type": "create_followup",
                "payload": {"name": "Max", "days": 3, "current_hour": 22},
                "confidence": 0.82,
            },
        )
        assert evaluate.status_code == 200
        body = evaluate.json()
        assert body["preference_bias"] < 0
        assert "decision_style" in body["bias_breakdown"]
        assert "time_window" in body["bias_breakdown"]
        assert body["confidence_effective"] < body["confidence_input"]


def test_autonomy_preference_store_communication_and_risk_bias_exposed():
    with TestClient(app) as client:
        client.post(
            "/auth/register",
            json={"email": "autonomy7@example.com", "password": "secret", "role": "OWNER"},
        )
        login = client.post(
            "/auth/login",
            data={"username": "autonomy7@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        patch = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={"autonomy_level": "L2", "action_policies": {"default": "inherit"}},
        )
        assert patch.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "autonomy7@example.com").first()
        _set_setting(
            session,
            f"profile:{user.id}:preferred_communication_style_json",
            json.dumps({"require_confirmation_external": True}),
        )
        _set_setting(session, f"profile:{user.id}:risk_profile_json", json.dumps({"financial_risk": "low"}))

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "autonomy7@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        email_eval = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={"action_type": "send_email", "payload": {"current_hour": 10}, "confidence": 0.9},
        )
        assert email_eval.status_code == 200
        email_body = email_eval.json()
        assert "communication_form" in email_body["bias_breakdown"]
        assert email_body["preference_bias"] < 0

        trade_eval = client.post(
            "/autonomy/evaluate",
            headers=headers,
            json={"action_type": "execute_trade", "payload": {"current_hour": 10}, "confidence": 0.9},
        )
        assert trade_eval.status_code == 200
        trade_body = trade_eval.json()
        assert "risk_profile" in trade_body["bias_breakdown"]
