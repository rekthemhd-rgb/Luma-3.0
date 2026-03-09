import os

TEST_DB_PATH = os.path.abspath("./test_jarvis_core_e2e.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_jarvis_core_e2e.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_core_e2e_structured_tasks_create_executes(monkeypatch):
    structured = (
        '{"intent":"task_create","confidence":0.95,"domain":"tasks","action":"create",'
        '"args":{"name":"Weekly Review vorbereiten"},"requires_followup":false}'
    )
    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", lambda *_args, **_kwargs: structured)

    with TestClient(app) as client:
        headers = _auth_headers(client, "core-e2e-tasks@example.com")
        res = client.post("/assistant-command", headers=headers, json={"text": "Bitte Weekly Review als Aufgabe anlegen"})
        assert res.status_code == 200
        body = res.json()
        execution = (body.get("goal_payload") or {}).get("execution") or {}
        assert execution.get("status") == "ok"
        task_id = (execution.get("result") or {}).get("task_id")
        assert isinstance(task_id, int)
        with get_session() as session:
            task = session.get(models.Task, task_id)
            assert task is not None


def test_core_e2e_structured_email_send_requires_approval(monkeypatch):
    structured = (
        '{"intent":"send_mail","confidence":0.94,"domain":"email","action":"send",'
        '"args":{"to":["max@example.com"],"body":"Hi Max","subject":"Update"},"requires_followup":false}'
    )
    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", lambda *_args, **_kwargs: structured)

    with TestClient(app) as client:
        headers = _auth_headers(client, "core-e2e-email@example.com")
        res = client.post("/assistant-command", headers=headers, json={"text": "Sende den Entwurf"})
        assert res.status_code == 200
        body = res.json()
        report = body.get("report_md") or ""
        # send_email should never auto-send without approval
        assert "Approval requested" in report


def test_core_e2e_proactive_loop_execution_metrics(monkeypatch):
    signal = type(
        "Signal",
        (),
        {
            "title": "Task Capture",
            "message": "capture next action",
            "suggested_actions": [{"domain": "tasks", "action": "create", "args": {"name": "Inbox zero"}, "risk_tier": 0}],
        },
    )()
    decision = type("Decision", (), {"signal": signal, "delivered": True})()
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.save_decision", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "app.routers.assistant_command.autonomy.check_or_request_approval",
        lambda *_args, **_kwargs: (type("D", (), {"allowed": True, "requires_approval": False})(), None),
    )
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda *_args, **_kwargs: {"status": "ok", "result": {"task_id": 1}},
    )

    with TestClient(app) as client:
        headers = _auth_headers(client, "core-e2e-proactive@example.com")
        res = client.post("/assistant-command", headers=headers, json={"text": "run proactive loop now"})
        assert res.status_code == 200
        report = res.json().get("report_md") or ""
        assert "auto_executed: 1" in report
        assert "auto_actions: tasks.create" in report
