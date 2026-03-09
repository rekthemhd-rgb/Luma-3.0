import json
import os
from types import SimpleNamespace

TEST_DB_PATH = os.path.abspath("./test_assistant_command.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_assistant_command.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from app.routers.calendar import get_calendar_client_optional
from app.routers.assistant_command import (
    _apply_clarification_confidence_bias,
    _clarify_action_request,
    _execute_actionspec,
    build_assistant_text,
    _load_active_mission,
    _save_active_mission,
    _load_operational_awareness,
    _load_self_heal_retry_state,
    _prioritize_self_heal_actions,
    _self_heal_retry_filter_actions,
    _self_heal_retry_mark_result,
    _self_heal_pc_actions_for_missing,
)
from libs.core import context_fusion, models
from libs.core.database import get_session
from libs.core.intent import IntentMatch


class FakeCalendarClient:
    def list(self, _time_min, _time_max):
        return []

    def create_event(self, title, start, end, location, attendees):
        return type(
            "Event",
            (),
            {
                "id": "evt-1",
                "title": title,
                "start": start,
                "end": end,
                "location": location,
                "attendees": attendees,
            },
        )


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


def test_assistant_command_german_night_mode_needs_confirmation():
    with TestClient(app) as client:
        headers = _auth_headers(client, "intent-de@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Jarvis, aktiviere Nachtmodus"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "activate_scene"
        assert "Needs confirmation" in (body.get("report_md") or "")

        logs = client.get("/audit-logs", headers=headers)
        assert logs.status_code == 200
        assert any("intent_match" in log["action"] for log in logs.json())


def test_assistant_command_english_briefing():
    with TestClient(app) as client:
        headers = _auth_headers(client, "intent-en@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Jarvis briefing please"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "daily_briefing"


def test_smalltalk_banter_enabled_by_default():
    with TestClient(app) as client:
        headers = _auth_headers(client, "smalltalk-banter-default@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "wie geht es dir"},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert "kurz spaeter" in report


def test_smalltalk_banter_can_be_disabled_via_setting():
    with TestClient(app) as client:
        headers = _auth_headers(client, "smalltalk-banter-off@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "smalltalk-banter-off@example.com").first()
            assert user is not None
            session.add(
                models.Setting(
                    key=f"assistant_banter_profile:{user.id}",
                    value=json.dumps({"enabled": False, "tease_level": 0, "humor_style": "dry"}),
                )
            )
            session.commit()
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "wie geht es dir"},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert "kurz spaeter" not in report


def test_profile_banter_patch_and_get():
    with TestClient(app) as client:
        headers = _auth_headers(client, "banter-profile-api@example.com")
        patch = client.patch(
            "/profile/banter",
            headers=headers,
            json={"enabled": True, "tease_level": 2, "humor_style": "playful"},
        )
        assert patch.status_code == 200
        body = patch.json()
        assert body["enabled"] is True
        assert int(body["tease_level"]) == 2
        assert body["humor_style"] == "playful"
        get_res = client.get("/profile/banter", headers=headers)
        assert get_res.status_code == 200
        get_body = get_res.json()
        assert get_body["enabled"] is True
        assert int(get_body["tease_level"]) == 2
        assert get_body["humor_style"] == "playful"


def test_proactive_loop_runs_with_no_signals(monkeypatch):
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [])
    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-empty@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Bitte starte die proaktive loop."},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "Proaktive Loop gelaufen: 0 Signale erkannt" in report


def test_proactive_loop_persists_prioritized_decisions(monkeypatch):
    saved: list[dict] = []
    signal = SimpleNamespace(title="E-Mail Batch Hinweis", message="4 wichtige Mails")
    decision = SimpleNamespace(signal=signal, delivered=True)
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr(
        "app.routers.assistant_command.proactive_attention.save_decision",
        lambda *_args, **_kwargs: saved.append({"ok": True}),
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-decisions@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "run proactive loop now"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "E-Mail Batch Hinweis" in report
        assert len(saved) == 1


def test_proactive_loop_auto_executes_allowed_action(monkeypatch):
    executed: list[dict] = []
    signal = SimpleNamespace(
        title="System Check",
        message="Run diagnostics now",
        suggested_actions=[
            {"domain": "system", "action": "diagnostics", "args": {}, "risk_tier": 0, "action_type": "check_system_health"}
        ],
    )
    decision = SimpleNamespace(signal=signal, delivered=True)
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.save_decision", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "app.routers.assistant_command.autonomy.check_or_request_approval",
        lambda *_args, **_kwargs: (SimpleNamespace(allowed=True, requires_approval=False), None),
    )
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda _session, _user, spec: executed.append(spec) or {"status": "ok"},
    )

    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-autoexec@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "run proactive loop now"})
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "auto_executed: 1" in report
        assert "auto_actions: system.diagnostics" in report
        assert executed
        assert executed[0]["domain"] == "system"
        assert executed[0]["action"] == "diagnostics"


def test_proactive_loop_requests_approval_when_required(monkeypatch):
    signal = SimpleNamespace(
        title="Trading Risk",
        message="Review risk",
        suggested_actions=[
            {"domain": "trading", "action": "optimize", "args": {"symbol": "BTC-EUR"}, "risk_tier": 2, "action_type": "review_trading_risk"}
        ],
    )
    decision = SimpleNamespace(signal=signal, delivered=True)
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.save_decision", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "app.routers.assistant_command.autonomy.check_or_request_approval",
        lambda *_args, **_kwargs: (SimpleNamespace(allowed=False, requires_approval=True), SimpleNamespace(id=123)),
    )
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda *_args, **_kwargs: {"status": "ok"},
    )

    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-approval@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "proactive loop bitte"})
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "approvals_requested: 1" in report
        assert "approval_ids: 123" in report
        assert "auto_executed: 0" in report


def test_proactive_loop_marks_failed_execution(monkeypatch):
    signal = SimpleNamespace(
        title="Diagnostics",
        message="Run checks",
        suggested_actions=[
            {"domain": "system", "action": "diagnostics", "args": {}, "risk_tier": 0, "action_type": "check_system_health"}
        ],
    )
    decision = SimpleNamespace(signal=signal, delivered=True)
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.save_decision", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "app.routers.assistant_command.autonomy.check_or_request_approval",
        lambda *_args, **_kwargs: (SimpleNamespace(allowed=True, requires_approval=False), None),
    )
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda *_args, **_kwargs: {"status": "failed"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-failedexec@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "run proactive loop now"})
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "auto_executed: 0" in report
        assert "execution_failed: 1" in report


def test_proactive_loop_auto_executes_tasks_create(monkeypatch):
    signal = SimpleNamespace(
        title="Task Capture",
        message="Capture next work item",
        suggested_actions=[
            {"domain": "tasks", "action": "create", "args": {"name": "QBR Slides fertig machen"}, "risk_tier": 0}
        ],
    )
    decision = SimpleNamespace(signal=signal, delivered=True)
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.collect_signals", lambda *_args, **_kwargs: [signal])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.apply_decision_engine", lambda *_args, **_kwargs: [decision])
    monkeypatch.setattr("app.routers.assistant_command.proactive_attention.save_decision", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        "app.routers.assistant_command.autonomy.check_or_request_approval",
        lambda *_args, **_kwargs: (SimpleNamespace(allowed=True, requires_approval=False), None),
    )
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda *_args, **_kwargs: {"status": "ok", "result": {"task_id": 42}},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "proactive-loop-tasks-create@example.com")
        response = client.post("/assistant-command", headers=headers, json={"text": "run proactive loop now"})
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "auto_executed: 1" in report
        assert "auto_actions: tasks.create" in report


def test_answer_guarantee_email_without_connector():
    with TestClient(app) as client:
        headers = _auth_headers(client, "answer-guarantee-noconn@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Hast du was aus meinen Mails?"},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert (
            ("google-connector" in report)
            or ("postfach ist leer" in report)
            or ("keine neuen mails" in report)
            or ("keine neuen e-mails" in report)
            or ("keine ungelesenen e-mails" in report)
        )


def test_answer_guarantee_email_uses_world_snapshot():
    with TestClient(app) as client:
        headers = _auth_headers(client, "answer-guarantee-world@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "answer-guarantee-world@example.com").first()
            assert user is not None
            session.add(
                models.WorldStateSnapshot(
                    user_id=user.id,
                    comms_summary_json={"unread_total": 4},
                    next_events_json=[],
                    active_tasks_json=[],
                    open_incidents_json=[],
                    derived_risks_json=[],
                )
            )
            session.commit()
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Was ist in meinen E-Mails los?"},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert ("4 ungelesene mails" in report) or ("4 ungelesene e-mails" in report)


def test_assistant_system_health_check_reports_missing_modules():
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-missing@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "# Checks" in report
        assert "Google calendar/email: missing" in report
        assert "Voice device token: missing" in report
        assert "# Next steps" in report


def test_assistant_command_refreshes_internal_operational_awareness():
    with TestClient(app) as client:
        headers = _auth_headers(client, "ops-awareness@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Hallo Jarvis"},
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "ops-awareness@example.com").first()
            assert user is not None
            awareness = _load_operational_awareness(session, user.id)
            assert isinstance(awareness, dict)
            assert "updated_at_unix" in awareness
            assert "pending_approvals" in awareness
            assert "open_task_runs" in awareness
            assert "open_followups" in awareness
            assert "missing_capabilities" in awareness


def test_action_request_sets_active_mission_done():
    with TestClient(app) as client:
        headers = _auth_headers(client, "mission-done@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Bitte pruef den systemstatus"},
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "mission-done@example.com").first()
            assert user is not None
            mission = _load_active_mission(session, user.id)
            assert isinstance(mission, dict)
            assert mission.get("status") == "done"
            assert mission.get("last_task_id") is not None


def test_action_request_followup_keeps_active_mission_tracked():
    with TestClient(app) as client:
        headers = _auth_headers(client, "mission-needs-input@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Bitte schick eine E-Mail"},
        )
        assert response.status_code == 200
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "mission-needs-input@example.com").first()
            assert user is not None
            mission = _load_active_mission(session, user.id)
            assert isinstance(mission, dict)
            assert mission.get("status") in {"accepted", "needs_input", "awaiting_approval", "done"}


def test_active_mission_storage_is_compact_and_does_not_overflow_settings():
    with TestClient(app) as client:
        headers = _auth_headers(client, "mission-storage-compact@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "mission-storage-compact@example.com").first()
            assert user is not None
            _save_active_mission(
                session,
                user.id,
                {
                    "mission_id": "abcdef1234567890",
                    "goal_text": "x" * 2000,
                    "status": "accepted",
                    "phase": "planning",
                    "blocker": "y" * 2000,
                    "updated_at_unix": 1,
                    "created_at_unix": 1,
                    "last_task_id": None,
                    "done_criteria": ["requested_outcome_delivered", "no_pending_blocker"],
                },
            )
            session.commit()
            row = (
                session.query(models.Setting)
                .filter(models.Setting.key == f"assistant_active_mission:{user.id}")
                .first()
            )
            assert row is not None
            assert row.value is not None
            assert len(row.value) <= 255
            mission = _load_active_mission(session, user.id)
            assert isinstance(mission, dict)
            assert mission.get("mission_id") == "abcdef1234567890"


def test_build_assistant_text_adds_operator_prefix_for_mission_status():
    task = models.Task(
        name="assistant_command",
        description="Follow-up required",
        goal_type="assistant_command",
        goal_payload={"mission": {"status": "needs_input"}},
        report_md="# Summary\nIch brauche noch: den Empfaenger.\n\n# Actions\n- followup",
        confirmed=True,
    )
    text = build_assistant_text(task)
    assert text.startswith("Ich brauche noch Details.")


def test_execute_actionspec_auto_replan_recovers(monkeypatch):
    calls: list[str] = []

    def fake_execute(_session, _user, spec):
        calls.append(str(spec.get("action") or ""))
        if len(calls) == 1:
            return {"status": "failed", "result": {"error": "temp"}}
        return {"status": "ok", "result": {"health": "ok"}}

    monkeypatch.setattr("app.routers.assistant_command.intent_action_engine.execute_action_spec", fake_execute)
    with TestClient(app) as client:
        _auth_headers(client, "replan-recover@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "replan-recover@example.com").first()
            assert user is not None
            task = _execute_actionspec(
                session,
                user,
                "Bitte pruef den Status",
                {"domain": "system", "action": "status", "args": {}, "risk_tier": 0},
                {},
                context_fusion.SessionContext(),
            )
            latest = (
                session.query(models.TaskRun)
                .filter(models.TaskRun.task_id == task.id)
                .order_by(models.TaskRun.id.desc())
                .first()
            )
            assert latest is not None
            assert latest.status == models.TaskStatus.SUCCESS
            assert len(calls) >= 2
            assert "auto-replan attempt" in (task.report_md or "")


def test_execute_actionspec_auto_replan_exhausted_marks_needs_human(monkeypatch):
    monkeypatch.setattr(
        "app.routers.assistant_command.intent_action_engine.execute_action_spec",
        lambda *_args, **_kwargs: {"status": "failed", "result": {"error": "hard-fail"}},
    )
    with TestClient(app) as client:
        _auth_headers(client, "replan-fail@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "replan-fail@example.com").first()
            assert user is not None
            task = _execute_actionspec(
                session,
                user,
                "Bitte pruef den Status",
                {"domain": "system", "action": "status", "args": {}, "risk_tier": 0},
                {},
                context_fusion.SessionContext(),
            )
            latest = (
                session.query(models.TaskRun)
                .filter(models.TaskRun.task_id == task.id)
                .order_by(models.TaskRun.id.desc())
                .first()
            )
            assert latest is not None
            assert latest.status == models.TaskStatus.NEEDS_HUMAN
            assert "failed after automatic replan" in ((task.report_md or "").lower())


def test_assistant_system_health_check_reports_ready_modules(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": True, "status": "ok"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-ready@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "system-health-ready@example.com").first()
            assert user is not None
            session.add(
                models.OAuthAccount(
                    provider="google",
                    user_id=user.id,
                    account_email=user.email,
                    access_token_enc="enc",
                    refresh_token_enc="enc-refresh",
                    scopes=["email.read", "calendar.read"],
                )
            )
            session.add(
                models.UserLocation(
                    user_id=user.id,
                    latitude=52.52,
                    longitude=13.405,
                    accuracy_meters=50.0,
                    source="test",
                )
            )
            session.add(models.MobilityProfile(user_id=user.id, default_mode="walk", buffer_minutes=10))
            session.add(
                models.HomeAssistantConfig(
                    user_id=user.id,
                    base_url="http://ha.local:8123",
                    token_enc="enc-ha",
                )
            )
            session.add(
                models.WorldStateSnapshot(
                    user_id=user.id,
                    location_json={"lat": 52.52, "lon": 13.405, "source": "test"},
                    next_events_json=[],
                    active_tasks_json=[],
                    open_incidents_json=[],
                    derived_risks_json=[],
                )
            )
            device = models.Device(name="voice-device")
            session.add(device)
            session.flush()
            session.add(
                models.DeviceToken(
                    device_id=device.id,
                    token_hash="hash-voice-ready",
                    scopes=["voice:write"],
                )
            )
            session.commit()

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "Google calendar/email: ok" in report
        assert "Location: ok" in report
        assert "Mobility profile: ok" in report
        assert "World model snapshot: ok" in report
        assert "Smart home: ok" in report
        assert "Voice device token: ok" in report
        assert "PC control agent: ok" in report


def test_assistant_system_health_check_reports_unreachable_pc_agent(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": False, "status": "unreachable", "detail": "timeout"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-pc-unreachable@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "PC control agent: unreachable" in report
        assert "Bring PC control agent online/reachable (timeout)." in report


def test_assistant_system_health_check_enqueues_pc_self_heal_approvals(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": True, "status": "ok"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-selfheal@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "# Self-heal" in report
        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pending = approvals.json()
        assert any(item.get("action_type") == "pc_control_action" for item in pending)


def test_assistant_system_health_check_unreachable_pc_agent_dispatches_self_heal(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": False, "status": "unreachable", "detail": "timeout"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-selfheal-unreachable@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "PC control agent: unreachable" in report
        assert "# Self-heal" in report
        assert "PC self-heal dispatched:" in report
        assert "PC self-heal skipped: PC control agent is not configured." not in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pending = approvals.json()
        assert any(item.get("action_type") == "pc_control_action" for item in pending)


def test_assistant_system_health_check_unreachable_timeout_adds_timeout_playbook(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": False, "status": "unreachable", "detail": "request timeout"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-timeout-playbook@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "Check PC agent process + network route (agent timeout)." in report


def test_assistant_system_health_check_unreachable_auth_adds_auth_playbook(monkeypatch):
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": False, "status": "unreachable", "detail": "401 unauthorized"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-auth-playbook@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "Verify PC_CONTROL_AGENT_TOKEN matches the PC agent token." in report


def test_self_heal_action_prioritization_timeout_prefers_diagnostics():
    actions = _self_heal_pc_actions_for_missing(["pc_agent_timeout", "google"])
    prioritized = _prioritize_self_heal_actions(actions, ["pc_agent_timeout", "google"], {"fallback_active": False})
    first_params = prioritized[0][1].get("params") if isinstance(prioritized[0][1], dict) else {}
    assert isinstance(first_params, dict)
    assert str(first_params.get("url") or "").endswith("/diagnostics")


def test_self_heal_action_prioritization_auth_prefers_setup():
    actions = _self_heal_pc_actions_for_missing(["pc_agent_auth", "google"])
    prioritized = _prioritize_self_heal_actions(actions, ["pc_agent_auth", "google"], {"fallback_active": False})
    first_params = prioritized[0][1].get("params") if isinstance(prioritized[0][1], dict) else {}
    assert isinstance(first_params, dict)
    assert str(first_params.get("url") or "").endswith("/setup")


def test_self_heal_action_prioritization_fallback_boosts_diagnostics():
    actions = _self_heal_pc_actions_for_missing(["pc_agent_timeout", "google"])
    prioritized = _prioritize_self_heal_actions(actions, ["pc_agent_timeout", "google"], {"fallback_active": True})
    first_params = prioritized[0][1].get("params") if isinstance(prioritized[0][1], dict) else {}
    assert isinstance(first_params, dict)
    assert str(first_params.get("url") or "").endswith("/diagnostics")


def test_self_heal_action_prioritization_service_gaps_prefers_core_setup_order():
    actions = _self_heal_pc_actions_for_missing(["google", "location", "world", "smarthome"])
    prioritized = _prioritize_self_heal_actions(
        actions,
        ["google", "location", "world", "smarthome"],
        {"fallback_active": False},
    )
    urls = []
    for _, payload in prioritized:
        params = payload.get("params") if isinstance(payload, dict) else {}
        urls.append(str((params or {}).get("url") or ""))
    assert len(urls) >= 3
    assert urls[0].endswith("/connectors")
    assert urls[1].endswith("/setup")
    assert urls[2].endswith("/world")


def test_system_health_self_heal_respects_max_actions_limit(monkeypatch):
    monkeypatch.setenv("JARVIS_PC_SELF_HEAL_MAX_ACTIONS", "2")
    monkeypatch.setenv("PC_CONTROL_AGENT_URL", "http://agent:8787")
    monkeypatch.setenv("PC_CONTROL_AGENT_TOKEN", "token")
    monkeypatch.setattr(
        "app.routers.assistant_command.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": True, "status": "ok"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "system-health-selfheal-limit@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L1",
                "action_policies": {"default": "inherit", "pc_control_action": "ask_first"},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "systemstatus"},
        )
        assert response.status_code == 200
        report = response.json().get("report_md") or ""
        assert "# Self-heal" in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pc_approvals = [item for item in approvals.json() if item.get("action_type") == "pc_control_action"]
        assert len(pc_approvals) == 2


def test_self_heal_retry_backoff_skips_failed_action():
    with TestClient(app) as client:
        headers = _auth_headers(client, "self-heal-backoff-skip@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "self-heal-backoff-skip@example.com").first()
            assert user is not None
            state: dict[str, dict[str, object]] = {}
            payload = {"action": "open_url", "params": {"url": "http://localhost:3000/diagnostics"}}
            _self_heal_retry_mark_result(session, user.id, state, payload, success=False)
            session.commit()

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "self-heal-backoff-skip@example.com").first()
            assert user is not None
            loaded = _load_self_heal_retry_state(session, user.id)
            actions = [("Open diagnostics page", {"action": "open_url", "params": {"url": "http://localhost:3000/diagnostics"}})]
            allowed, skipped = _self_heal_retry_filter_actions(session, user.id, actions, loaded)
            assert skipped == 1
            assert not allowed


def test_self_heal_retry_backoff_clears_after_success():
    with TestClient(app) as client:
        headers = _auth_headers(client, "self-heal-backoff-clear@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "self-heal-backoff-clear@example.com").first()
            assert user is not None
            state: dict[str, dict[str, object]] = {}
            payload = {"action": "open_url", "params": {"url": "http://localhost:3000/diagnostics"}}
            _self_heal_retry_mark_result(session, user.id, state, payload, success=False)
            _self_heal_retry_mark_result(session, user.id, state, payload, success=True)
            session.commit()

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "self-heal-backoff-clear@example.com").first()
            assert user is not None
            loaded = _load_self_heal_retry_state(session, user.id)
            actions = [("Open diagnostics page", {"action": "open_url", "params": {"url": "http://localhost:3000/diagnostics"}})]
            allowed, skipped = _self_heal_retry_filter_actions(session, user.id, actions, loaded)
            assert skipped == 0
            assert len(allowed) == 1


def test_profile_onboarding_answer_is_not_misclassified_as_action():
    with TestClient(app) as client:
        headers = _auth_headers(client, "intent-profile@example.com")
        start = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "vervollstaendige bitte mein nutzerprofil"},
        )
        assert start.status_code == 200
        follow = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich will in den naechsten 14 Tagen drei konkrete Angebote raus schicken."},
        )
        assert follow.status_code == 200
        report_md = (follow.json().get("report_md") or "").lower()
        assert "naechste frage" in report_md or "gespeichert" in report_md
        assert "meinst du datei" not in report_md


def test_profile_onboarding_pending_does_not_override_action_request():
    with TestClient(app) as client:
        headers = _auth_headers(client, "profile-action-priority@example.com")
        start = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "vervollstaendige bitte mein nutzerprofil"},
        )
        assert start.status_code == 200
        action = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Erstelle bitte eine Integration fuer Wetterdaten."},
        )
        assert action.status_code == 200
        report_md = (action.json().get("report_md") or "").lower()
        assert "profile_onboarding_answer" not in report_md
        assert "danke, gespeichert" not in report_md
        assert "naechste frage" not in report_md
        assert "integration" in report_md and "wetter" in report_md


def test_profile_onboarding_pending_does_not_consume_operational_followup_text():
    with TestClient(app) as client:
        headers = _auth_headers(client, "profile-action-priority-2@example.com")
        start = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "vervollstaendige bitte mein nutzerprofil"},
        )
        assert start.status_code == 200
        action = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "So schnell wie moeglich, ich moechte eine wetterdaten integration."},
        )
        assert action.status_code == 200
        report_md = (action.json().get("report_md") or "").lower()
        assert "profile_onboarding_answer" not in report_md
        assert "danke, gespeichert" not in report_md
        assert "naechste frage" not in report_md


def test_clarify_action_request_task_like_question_is_specific():
    text = "Ich muss das Angebot fuer Nordstern bis morgen fertig machen."
    response = _clarify_action_request(text, "de")
    lowered = response.lower()
    assert "aufgabe" in lowered
    assert "naechste schritt" in lowered or "naechsten schritt" in lowered
    assert "bis wann" in lowered


def test_clarify_action_request_delegation_question_is_specific():
    text = "Kannst du Max briefen?"
    response = _clarify_action_request(text, "de")
    lowered = response.lower()
    assert "delegieren" in lowered
    assert "wer genau" in lowered
    assert "bis wann" in lowered


def test_clarify_action_request_uncertain_task_prompts_confirm_first():
    text = "Vielleicht sollte ich Anna nachfassen."
    response = _clarify_action_request(text, "de")
    lowered = response.lower()
    assert "unsicher" in lowered
    assert "follow-up" in lowered
    assert "soll ich" in lowered


def test_clarification_kind_is_tracked_in_settings():
    with TestClient(app) as client:
        headers = _auth_headers(client, "clarification-stats@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Mach bitte etwas."},
        )
        assert response.status_code == 200
        body = response.json()
        payload = body.get("goal_payload") or {}
        assert payload.get("clarification_kind") == "generic"

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "clarification-stats@example.com").first()
        key = f"assistant_clarification_stats:{user.id}"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        assert row is not None
        stats = json.loads(row.value or "{}")
        assert int(stats.get("generic", 0) or 0) >= 1


def test_clarification_stats_reduce_followup_implicit_confidence():
    with TestClient(app) as client:
        headers = _auth_headers(client, "clarification-bias@example.com")
        assert headers.get("Authorization")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "clarification-bias@example.com").first()
        key = f"assistant_clarification_stats:{user.id}"
        session.add(
            models.Setting(
                key=key,
                value=json.dumps(
                    {"uncertain_followup": 3, "task_followup": 2, "generic": 1},
                    separators=(",", ":"),
                ),
            )
        )
        session.commit()
        intent = IntentMatch(intent="create_followup", payload={}, implicit_pattern="implicit_followup")
        delta = _apply_clarification_confidence_bias(session, user.id, intent)
        assert delta < 0


def test_implicit_followup_intent_without_direct_command():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-followup@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "assistant_command"
        assert "create_followup" in (body.get("report_md") or "")
        assert "Reminder set" in (body.get("report_md") or "")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-followup@example.com").first()
        followup = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id, models.FollowUp.suggested_action.ilike("%Anna%"))
            .first()
        )
        assert followup is not None


def test_implicit_task_like_intent_creates_followup_item():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-tasklike@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich muss Angebot fuer Kunde Nordstern bis morgen fertig machen."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "create_followup" in report
        assert "follow-up reminder created" in report

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-tasklike@example.com").first()
        followup = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id)
            .order_by(models.FollowUp.id.desc())
            .first()
        )
        assert followup is not None
        assert "angebot" in (followup.suggested_action or "").lower()


def test_implicit_task_like_intent_sets_high_priority_from_wording():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-task-priority@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich muss das Angebot fuer Nordstern diese Woche zuerst finalisieren."},
        )
        assert response.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-task-priority@example.com").first()
        followups = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id)
            .order_by(models.FollowUp.id.desc())
            .all()
        )
        assert followups
        target = next(
            (item for item in followups if "angebot" in str(item.suggested_action or "").lower()),
            None,
        )
        assert target is not None
        assert int(target.priority or 0) >= 80


def test_implicit_task_sequence_creates_followup_queue():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-task-queue@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={
                "text": "Ich muss zuerst das Angebot finalisieren, dann die Folien updaten und danach Max briefen."
            },
        )
        assert response.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-task-queue@example.com").first()
        followups = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id)
            .order_by(models.FollowUp.id.asc())
            .all()
        )
        assert len(followups) >= 3
        actions = [str(item.suggested_action or "").lower() for item in followups]
        assert any("angebot" in action for action in actions)
        assert any("folien" in action for action in actions)
        assert any("briefen" in action for action in actions)


def test_implicit_delegation_creates_contact_linked_followup():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-delegation@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "implicit-delegation@example.com").first()
            key = f"assistant_profile_onboarding_pending:{user.id}"
            row = session.query(models.Setting).filter(models.Setting.key == key).first()
            if row:
                row.value = "0"
                session.add(row)
            else:
                session.add(models.Setting(key=key, value="0"))
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Max soll mir bis morgen die Zahlen schicken, ich muss ihn erinnern."},
        )
        assert response.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-delegation@example.com").first()
        contact = (
            session.query(models.Contact)
            .filter(models.Contact.user_id == user.id, models.Contact.name.ilike("max"))
            .first()
        )
        assert contact is not None
        followup = (
            session.query(models.FollowUp)
            .filter(models.FollowUp.user_id == user.id, models.FollowUp.contact_id == contact.id)
            .order_by(models.FollowUp.id.desc())
            .first()
        )
        assert followup is not None
        assert "max" in str(followup.suggested_action or "").lower()


def test_implicit_work_style_preference_without_direct_command():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-workstyle@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Morgens waere weniger Meetings besser, dazu kurze Antworten."},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "assistant_command"
        assert "update_work_style" in (body.get("report_md") or "")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-workstyle@example.com").first()
        profile = session.query(models.WorkStyleProfile).filter(models.WorkStyleProfile.user_id == user.id).first()
        assert profile is not None
        assert profile.meeting_density_preference == "no_morning"
        assert profile.preferred_response_speed == "summary"


def test_implicit_schedule_intent_without_direct_command():
    app.dependency_overrides[get_calendar_client_optional] = lambda: FakeCalendarClient()
    try:
        with TestClient(app) as client:
            headers = _auth_headers(client, "implicit-schedule@example.com")
            response = client.post(
                "/assistant-command",
                headers=headers,
                json={"text": "Mit Max naechste Woche abstimmen waere gut."},
            )
            assert response.status_code == 200
            body = response.json()
            assert body["goal_type"] == "schedule_meeting"
            assert "Approval requested" in (body.get("report_md") or "")

            approvals = client.get("/approvals/pending", headers=headers)
            assert approvals.status_code == 200
            assert len(approvals.json()) >= 1
    finally:
        app.dependency_overrides.clear()


def test_implicit_email_reply_requires_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-email@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Max sollte heute eine Antwort von mir bekommen, waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "assistant_command"
        assert "Approval requested" in (body.get("report_md") or "")
        assert "Email draft ready for Max" in (body.get("report_md") or "")
        assert "Subject:" in (body.get("report_md") or "")

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pending = approvals.json()
        assert len(pending) >= 1
        assert any(item.get("action_type") == "send_email" for item in pending)


def test_implicit_email_reply_from_obligation_phrase_requires_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-email-obligation@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich muss an max noch heute antworten."},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["goal_type"] == "assistant_command"
        assert "Approval requested" in (body.get("report_md") or "")
        assert "Email draft ready for Max" in (body.get("report_md") or "")


def test_implicit_schedule_from_obligation_phrase():
    app.dependency_overrides[get_calendar_client_optional] = lambda: FakeCalendarClient()
    try:
        with TestClient(app) as client:
            headers = _auth_headers(client, "implicit-schedule-obligation@example.com")
            response = client.post(
                "/assistant-command",
                headers=headers,
                json={"text": "Ich muss naechste Woche mit Nina sprechen."},
            )
            assert response.status_code == 200
            body = response.json()
            assert body["goal_type"] == "schedule_meeting"
            assert "Approval requested" in (body.get("report_md") or "")
    finally:
        app.dependency_overrides.clear()


def test_implicit_pattern_confidence_bias_can_recover_low_confidence_phrase():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-bias@example.com")

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-bias@example.com").first()
        key = f"assistant_implicit_pattern:{user.id}:implicit_email_reply"
        existing = session.query(models.Setting).filter(models.Setting.key == key).first()
        if existing:
            existing.value = '{"success":10,"failure":0}'
            session.add(existing)
        else:
            session.add(models.Setting(key=key, value='{"success":10,"failure":0}'))
        session.commit()

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "implicit-bias@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Max sollte vielleicht oder spaeter eine Antwort von mir bekommen, waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        assert "Email draft ready for Max" in (body.get("report_md") or "")


def test_implicit_followup_policy_ask_forces_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-ask@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        policy = client.post(
            "/learning/implicit-patterns/implicit_followup/policy",
            headers=headers,
            json={"policy": "ask"},
        )
        assert policy.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        assert "pending approval" in (body.get("report_md") or "").lower()

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert any(item.get("action_type") == "create_followup" for item in approvals.json())

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-ask@example.com").first()
        key = f"assistant_implicit_policy_stats:{user.id}:implicit_followup"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        assert row is not None
        stats = json.loads(row.value)
        assert int(stats.get("ask_forced", 0)) >= 1


def test_implicit_followup_policy_off_blocks_implicit_execution():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-off@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        policy = client.post(
            "/learning/implicit-patterns/implicit_followup/policy",
            headers=headers,
            json={"policy": "off"},
        )
        assert policy.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        assert "implicit execution for implicit_followup is disabled" in (body.get("report_md") or "").lower()

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-off@example.com").first()
        followup = session.query(models.FollowUp).filter(models.FollowUp.user_id == user.id).first()
        assert followup is None
        key = f"assistant_implicit_policy_stats:{user.id}:implicit_followup"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        assert row is not None
        stats = json.loads(row.value)
        assert int(stats.get("off_blocked", 0)) >= 1


def test_implicit_schedule_policy_ask_adds_policy_note():
    app.dependency_overrides[get_calendar_client_optional] = lambda: FakeCalendarClient()
    try:
        with TestClient(app) as client:
            headers = _auth_headers(client, "implicit-schedule-policy@example.com")
            policy = client.post(
                "/learning/implicit-patterns/implicit_schedule/policy",
                headers=headers,
                json={"policy": "ask"},
            )
            assert policy.status_code == 200
            response = client.post(
                "/assistant-command",
                headers=headers,
                json={"text": "Ich muss naechste Woche mit Nina sprechen."},
            )
            assert response.status_code == 200
            body = response.json()
            report = (body.get("report_md") or "").lower()
            assert "approval requested" in report
            assert "forced ask-first behavior" in report
    finally:
        app.dependency_overrides.clear()


def test_implicit_email_policy_ask_adds_policy_note():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-email-policy@example.com")
        policy = client.post(
            "/learning/implicit-patterns/implicit_email_reply/policy",
            headers=headers,
            json={"policy": "ask"},
        )
        assert policy.status_code == 200
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich muss an max noch heute antworten."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "approval requested" in report
        assert "forced ask-first behavior" in report


def test_pc_control_explicit_intent_creates_approval_by_default():
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-default-approval@example.com")
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Open example.com"},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "approval requested" in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert any(item.get("action_type") == "pc_control_action" for item in approvals.json())


def test_pc_control_implicit_low_confidence_asks_for_clarification():
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-implicit-clarify@example.com")
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "pc-implicit-clarify@example.com").first()
            key = f"assistant_profile_onboarding_pending:{user.id}"
            row = session.query(models.Setting).filter(models.Setting.key == key).first()
            if row:
                row.value = "0"
                session.add(row)
            else:
                session.add(models.Setting(key=key, value="0"))
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Ich sollte example.com im Browser anschauen."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "clarify_action" in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert not any(item.get("action_type") == "pc_control_action" for item in approvals.json())


def test_pc_control_auto_execute_when_policy_allows(monkeypatch):
    calls: list[dict] = []

    def _fake_execute(session, user, payload, *, source):
        calls.append({"user_id": user.id, "payload": payload, "source": source})
        return {"status": "executed"}

    monkeypatch.setattr("app.routers.assistant_command.execute_pc_control_action", _fake_execute)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-auto-exec@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "pc_control_action": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.5, "ask_first_min": 0.45},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Open example.com"},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "pc control action executed" in report
        assert calls
        assert calls[0]["payload"]["action"] == "open_url"

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert not any(item.get("action_type") == "pc_control_action" for item in approvals.json())


def test_pc_control_implicit_low_risk_auto_executes_when_policy_allows(monkeypatch):
    calls: list[dict] = []

    def _fake_execute(session, user, payload, *, source):
        calls.append({"user_id": user.id, "payload": payload, "source": source})
        return {"status": "executed"}

    def _fake_match_intent(_text: str):
        return IntentMatch(
            intent="pc_control_action",
            payload={"action": "open_url", "params": {"url": "https://example.com"}},
            confidence=0.62,
            implicit_pattern="implicit_pc_control",
        )

    monkeypatch.setattr("app.routers.assistant_command.execute_pc_control_action", _fake_execute)
    monkeypatch.setattr("app.routers.assistant_command.match_intent", _fake_match_intent)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-implicit-auto-exec@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "pc_control_action": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.5, "ask_first_min": 0.45},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Could you handle that when you get a chance?"},
        )
        assert response.status_code == 200
        assert calls
        assert calls[0]["payload"]["action"] == "open_url"
        assert calls[0]["payload"]["params"]["url"] == "https://example.com"

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert not any(item.get("action_type") == "pc_control_action" for item in approvals.json())


def test_pc_control_implicit_high_risk_forces_approval(monkeypatch):
    calls: list[dict] = []

    def _fake_execute(session, user, payload, *, source):
        calls.append({"user_id": user.id, "payload": payload, "source": source})
        return {"status": "executed"}

    def _fake_match_intent(_text: str):
        return IntentMatch(
            intent="pc_control_action",
            payload={"action": "click", "params": {"button": "left"}},
            confidence=0.95,
            implicit_pattern="implicit_pc_control",
        )

    monkeypatch.setattr("app.routers.assistant_command.execute_pc_control_action", _fake_execute)
    monkeypatch.setattr("app.routers.assistant_command.match_intent", _fake_match_intent)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-implicit-highrisk@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "pc_control_action": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Das sollte ich mal klicken."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "approval requested" in report
        assert "not low-risk" in report
        assert not calls

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert any(item.get("action_type") == "pc_control_action" for item in approvals.json())


def test_pc_control_fallback_active_forces_approval(monkeypatch):
    calls: list[dict] = []

    def _fake_execute(session, user, payload, *, source):
        calls.append({"user_id": user.id, "payload": payload, "source": source})
        return {"status": "executed"}

    monkeypatch.setattr("app.routers.assistant_command.execute_pc_control_action", _fake_execute)
    monkeypatch.setattr("app.routers.assistant_command.is_pc_control_fallback_active", lambda *_args, **_kwargs: True)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-fallback-active@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "pc_control_action": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Open example.com"},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "approval requested" in report
        assert "fallback is active" in report
        assert "can clear the fallback lock" in report
        assert not calls


def test_implicit_followup_uncertain_wording_forces_approval():
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-uncertain@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut, eventuell."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "pending approval" in report
        assert "uncertain user wording" in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert any(item.get("action_type") == "create_followup" for item in approvals.json())


def test_implicit_followup_adaptive_bias_forces_approval(monkeypatch):
    monkeypatch.setattr(
        "app.routers.assistant_command.match_intent",
        lambda _text: IntentMatch(
            intent="create_followup",
            payload={"name": "Anna", "days": 3, "text": "Anna nachfassen in 3 Tagen waere gut."},
            confidence=0.82,
            implicit_pattern="implicit_followup",
        ),
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-adaptive-ask@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-adaptive-ask@example.com").first()
        key = f"assistant_clarification_stats:{user.id}"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        payload = '{"uncertain_followup":3,"task_followup":2,"generic":1}'
        if row:
            row.value = payload
            session.add(row)
        else:
            session.add(models.Setting(key=key, value=payload))
        session.commit()

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "implicit-adaptive-ask@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "pending approval" in report
        assert "repeated clarification history" in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert any(item.get("action_type") == "create_followup" for item in approvals.json())

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-adaptive-ask@example.com").first()
        key = f"assistant_implicit_policy_stats:{user.id}:implicit_followup"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        assert row is not None
        stats = json.loads(row.value)
        assert int(stats.get("adaptive_forced_ask", 0)) >= 1


def test_implicit_followup_adaptive_bias_relaxes_after_stable_success(monkeypatch):
    monkeypatch.setattr(
        "app.routers.assistant_command.match_intent",
        lambda _text: IntentMatch(
            intent="create_followup",
            payload={"name": "Anna", "days": 3, "text": "Anna nachfassen in 3 Tagen waere gut."},
            confidence=0.82,
            implicit_pattern="implicit_followup",
        ),
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-adaptive-relax@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-adaptive-relax@example.com").first()
        clarification_key = f"assistant_clarification_stats:{user.id}"
        clarification_row = session.query(models.Setting).filter(models.Setting.key == clarification_key).first()
        clarification_payload = '{"uncertain_followup":3,"task_followup":2,"generic":1}'
        if clarification_row:
            clarification_row.value = clarification_payload
            session.add(clarification_row)
        else:
            session.add(models.Setting(key=clarification_key, value=clarification_payload))
        pattern_key = f"assistant_implicit_pattern:{user.id}:implicit_followup"
        pattern_row = session.query(models.Setting).filter(models.Setting.key == pattern_key).first()
        pattern_payload = '{"success":8,"failure":1}'
        if pattern_row:
            pattern_row.value = pattern_payload
            session.add(pattern_row)
        else:
            session.add(models.Setting(key=pattern_key, value=pattern_payload))
        session.commit()

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "implicit-adaptive-relax@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        body = response.json()
        report = (body.get("report_md") or "").lower()
        assert "follow-up reminder created" in report
        assert "approval requested" not in report

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        assert not any(item.get("action_type") == "create_followup" for item in approvals.json())


def test_implicit_followup_adaptive_bias_can_be_disabled(monkeypatch):
    monkeypatch.setenv("JARVIS_ADAPTIVE_POLICY_ENABLED", "false")
    monkeypatch.setattr(
        "app.routers.assistant_command.match_intent",
        lambda _text: IntentMatch(
            intent="create_followup",
            payload={"name": "Anna", "days": 3, "text": "Anna nachfassen in 3 Tagen waere gut."},
            confidence=0.82,
            implicit_pattern="implicit_followup",
        ),
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-adaptive-disabled@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-adaptive-disabled@example.com").first()
        key = f"assistant_clarification_stats:{user.id}"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        payload = '{"uncertain_followup":3,"task_followup":2,"generic":1}'
        if row:
            row.value = payload
            session.add(row)
        else:
            session.add(models.Setting(key=key, value=payload))
        session.commit()

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "implicit-adaptive-disabled@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert "follow-up reminder created" in report
        assert "approval requested" not in report


def test_implicit_followup_adaptive_bias_respects_delta_threshold(monkeypatch):
    monkeypatch.setenv("JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD", "-0.2")
    monkeypatch.setattr(
        "app.routers.assistant_command.match_intent",
        lambda _text: IntentMatch(
            intent="create_followup",
            payload={"name": "Anna", "days": 3, "text": "Anna nachfassen in 3 Tagen waere gut."},
            confidence=0.82,
            implicit_pattern="implicit_followup",
        ),
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "implicit-adaptive-threshold@example.com")
        settings = client.patch(
            "/autonomy/settings",
            headers=headers,
            json={
                "autonomy_level": "L2",
                "action_policies": {"default": "inherit", "create_followup": "auto_execute"},
                "confidence_thresholds": {"auto_execute_min": 0.55, "ask_first_min": 0.5},
            },
        )
        assert settings.status_code == 200

    with get_session() as session:
        user = session.query(models.User).filter(models.User.email == "implicit-adaptive-threshold@example.com").first()
        key = f"assistant_clarification_stats:{user.id}"
        row = session.query(models.Setting).filter(models.Setting.key == key).first()
        payload = '{"uncertain_followup":3,"task_followup":2,"generic":1}'
        if row:
            row.value = payload
            session.add(row)
        else:
            session.add(models.Setting(key=key, value=payload))
        session.commit()

    with TestClient(app) as client:
        login = client.post(
            "/auth/login",
            data={"username": "implicit-adaptive-threshold@example.com", "password": "secret"},
        )
        headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
        response = client.post(
            "/assistant-command",
            headers=headers,
            json={"text": "Anna nachfassen in 3 Tagen waere gut."},
        )
        assert response.status_code == 200
        report = (response.json().get("report_md") or "").lower()
        assert "follow-up reminder created" in report
        assert "approval requested" not in report
