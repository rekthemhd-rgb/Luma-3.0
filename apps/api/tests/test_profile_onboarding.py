import os
import uuid

TEST_DB_PATH = os.path.abspath("./test_profile_onboarding.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_profile_onboarding.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import context_fusion, models
from libs.core.database import get_session


def _device_headers(client: TestClient) -> dict:
    owner_email = f"profile-owner-{uuid.uuid4().hex[:8]}@example.com"
    owner = client.post(
        "/setup/complete_step",
        json={"step": "create_owner", "owner_email": owner_email, "owner_password": "owner-pass"},
    )
    assert owner.status_code == 200
    pair = client.post(
        "/setup/complete_step",
        json={"step": "pair_device", "device_name": f"profile-{uuid.uuid4().hex[:6]}", "device_type": "phone"},
    )
    assert pair.status_code == 200
    complete = client.post("/devices/pair/complete", json={"pairing_token": pair.json()["pairing_token"]})
    assert complete.status_code == 200
    return {"X-Device-Token": complete.json()["device_token"]}


def _reset_profile_state(user_id: int) -> None:
    with get_session() as session:
        rows = (
            session.query(models.Setting)
            .filter(models.Setting.key.like(f"profile:{user_id}:%"))
            .all()
        )
        for row in rows:
            session.delete(row)


def test_onboarding_questions_returned_in_order():
    with TestClient(app) as client:
        headers = _device_headers(client)
        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        _reset_profile_state(int(who.json()["user_id"]))
        res = client.get("/profile/onboarding/questions", headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["module"] == "work_projects"
        ids = [item["id"] for item in body["questions"]]
        assert ids == ["work_projects"]
        assert int(body["answered"]) == 0
        assert int(body["remaining"]) == int(body["total"])
        assert int(body["completeness_score"]) == 0
        assert body["next_question_id"] == "work_projects"


def test_answers_persist_correctly():
    with TestClient(app) as client:
        headers = _device_headers(client)
        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        _reset_profile_state(int(who.json()["user_id"]))
        ans = client.post(
            "/profile/onboarding/answer",
            headers=headers,
            json={"question_id": "decision_risk", "answer": "low risk"},
        )
        assert ans.status_code == 200
        profile = client.get("/profile", headers=headers)
        assert profile.status_code == 200
        risk = profile.json()["risk_profile_json"]
        assert str(risk.get("financial_risk")).lower() == "low risk"


def test_profile_summary_updates():
    with TestClient(app) as client:
        headers = _device_headers(client)
        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        _reset_profile_state(int(who.json()["user_id"]))
        first = client.post(
            "/profile/onboarding/answer",
            headers=headers,
            json={"question_id": "work_projects", "answer": ["Jarvis", "Trading", "Ops"]},
        )
        assert first.status_code == 200
        body = first.json()
        summary = body["summary_json"]
        assert summary.get("top_projects")
        assert any("Jarvis" in str(item) for item in summary.get("top_projects", []))


def test_context_bundle_includes_profile_data():
    with TestClient(app) as client:
        headers = _device_headers(client)
        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        _reset_profile_state(int(who.json()["user_id"]))
        ans1 = client.post(
            "/profile/onboarding/answer",
            headers=headers,
            json={"question_id": "decision_risk", "answer": "conservative"},
        )
        assert ans1.status_code == 200
        ans2 = client.post(
            "/profile/onboarding/answer",
            headers=headers,
            json={"question_id": "productivity_peak", "answer": "morning"},
        )
        assert ans2.status_code == 200

        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        user_id = int(who.json()["user_id"])
        with get_session() as session:
            user = session.get(models.User, user_id)
            context = context_fusion.load_session_context(session, user_id, {})
            bundle = context_fusion.build_context_bundle(session, user, "optimize strategy", context)
            assert "user_profile_summary" in bundle
            assert "trading_guidance" in bundle
            assert bundle["trading_guidance"].get("risk_level") is not None
            assert "productivity_guidance" in bundle
            assert "conversation_timing" in bundle
            assert "seconds_since_last_interaction" in bundle["conversation_timing"]


def test_onboarding_progress_fields_advance_after_answer():
    with TestClient(app) as client:
        headers = _device_headers(client)
        who = client.get("/whoami/device", headers=headers)
        assert who.status_code == 200
        _reset_profile_state(int(who.json()["user_id"]))

        initial = client.get("/profile/onboarding/questions", headers=headers)
        assert initial.status_code == 200
        initial_body = initial.json()
        assert initial_body["next_question_id"] == "work_projects"
        assert int(initial_body["answered"]) == 0

        ans = client.post(
            "/profile/onboarding/answer",
            headers=headers,
            json={"question_id": "work_projects", "answer": ["Jarvis"]},
        )
        assert ans.status_code == 200

        nxt = client.get("/profile/onboarding/questions", headers=headers)
        assert nxt.status_code == 200
        body = nxt.json()
        assert int(body["answered"]) >= 1
        assert int(body["remaining"]) <= int(body["total"]) - 1
        assert body["next_question_id"] != "work_projects"
