import os

TEST_DB_PATH = os.path.abspath("./test_intent_action_mapping_engine.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_intent_action_mapping_engine.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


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


def test_intent_mapping_returns_actionspec(monkeypatch):
    structured = (
        '{"intent":"world_search","confidence":0.93,"domain":"world","action":"query",'
        '"args":{"query":"budget meeting"},"requires_followup":false}'
    )

    def _fake_llm(*_args, **_kwargs):
        return structured

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        headers = _auth_headers(client, "actionspec@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "Suche Budget Meeting"})
        assert response.status_code == 200
        payload = response.json().get("goal_payload") or {}
        action_spec = payload.get("action_spec") or {}
        assert action_spec.get("domain") == "world"
        assert action_spec.get("action") == "query"
        assert isinstance(action_spec.get("risk_tier"), int)
        assert 0 <= action_spec.get("risk_tier") <= 3


def test_low_confidence_stays_conversational(monkeypatch):
    calls = {"count": 0}

    def _fake_llm(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return (
                '{"intent":"unclear","confidence":0.22,"domain":"world","action":"query",'
                '"args":{"query":"x"},"requires_followup":false}'
            )
        return "Nur normale Konversation."

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        headers = _auth_headers(client, "lowconf@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "Was meinst du?"})
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "assistant_command"
        assert "Nur normale Konversation." in (body.get("report_md") or "")
        assert "action_spec" not in (body.get("goal_payload") or {})


def test_tier2_triggers_approval(monkeypatch):
    structured = (
        '{"intent":"send_mail","confidence":0.95,"domain":"email","action":"send",'
        '"args":{"to":["max@example.com"],"body":"Hallo"},"requires_followup":false}'
    )

    def _fake_llm(*_args, **_kwargs):
        return structured

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        email = "tier2@example.com"
        headers = _auth_headers(client, email)
        response = client.post("/assistant-command", headers=headers, json={"text": "Sende die Mail an Max"})
        assert response.status_code == 200
        assert "Approval requested" in (response.json().get("report_md") or "")

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            approval = (
                session.query(models.ApprovalRequest)
                .filter(models.ApprovalRequest.user_id == user.id)
                .order_by(models.ApprovalRequest.created_at.desc())
                .first()
            )
            assert approval is not None


def test_followup_works_across_two_messages(monkeypatch):
    calls = {"count": 0}

    def _fake_llm(*_args, **_kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            return (
                '{"intent":"send_mail","confidence":0.96,"domain":"email","action":"send",'
                '"args":{"body":"Das Update ist fertig"},"requires_followup":true}'
            )
        return "this is not json"

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        email = "followup@example.com"
        headers = _auth_headers(client, email)
        first = client.post("/assistant-command", headers=headers, json={"text": "Schick ihm das Update"})
        assert first.status_code == 200
        assert "Ich brauche noch" in (first.json().get("report_md") or "")

        second = client.post("/assistant-command", headers=headers, json={"text": "an max@example.com"})
        assert second.status_code == 200
        assert "Approval requested" in (second.json().get("report_md") or "")

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            pending_key = f"assistant_pending_action:{user.id}"
            pending = session.query(models.Setting).filter(models.Setting.key == pending_key).first()
            assert pending is None


def test_tasks_actionspec_executes_end_to_end(monkeypatch):
    structured = (
        '{"intent":"task_create","confidence":0.94,"domain":"tasks","action":"create",'
        '"args":{"name":"QBR Slides finalisieren"},"requires_followup":false}'
    )

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", lambda *_args, **_kwargs: structured)

    with TestClient(app) as client:
        email = "actionspec-tasks-e2e@example.com"
        headers = _auth_headers(client, email)
        response = client.post("/assistant-command", headers=headers, json={"text": "Leg eine Aufgabe fuer QBR Slides an"})
        assert response.status_code == 200
        body = response.json()
        goal_payload = body.get("goal_payload") or {}
        action_spec = goal_payload.get("action_spec") or {}
        execution = goal_payload.get("execution") or {}
        assert action_spec.get("domain") == "tasks"
        assert action_spec.get("action") == "create"
        assert execution.get("status") == "ok"
        task_id = (execution.get("result") or {}).get("task_id")
        assert isinstance(task_id, int)

        with get_session() as session:
            task = session.get(models.Task, task_id)
            assert task is not None
            assert "QBR" in task.name
