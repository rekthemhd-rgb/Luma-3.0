import base64
import json
import os
from datetime import datetime

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./test_diagnostics.db"
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("MAPS_PROVIDER", "null")
os.environ["DEFAULT_OWNER_EMAIL"] = "owner@example.com"
os.environ["DEFAULT_OWNER_PASSWORD"] = "owner"
os.environ.setdefault("PASSWORD_HASH_SCHEME", "pbkdf2_sha256")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from libs.core import models
from libs.core.database import Base, engine, get_session


def _reset_db() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with get_session() as session:
        session.add(
            models.User(
                email=os.environ["DEFAULT_OWNER_EMAIL"],
                hashed_password="placeholder",
                role=models.UserRole.OWNER,
            )
        )


def _auth_headers(client: TestClient) -> dict:
    client.post(
        "/auth/register",
        json={"email": "diag@example.com", "password": "secret", "role": "OWNER"},
    )
    login = client.post(
        "/auth/login",
        data={"username": "diag@example.com", "password": "secret"},
    )
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_diagnostics_report(monkeypatch) -> None:
    _reset_db()
    os.environ["ALEXA_PROXY_URL"] = "https://alexa.example"
    monkeypatch.setenv("JARVIS_ADAPTIVE_POLICY_ENABLED", "false")
    monkeypatch.setenv("JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD", "-0.2")
    monkeypatch.setattr("app.diagnostics._pc_control_status", lambda: {
        "configured": False,
        "agent_url": None,
        "agent_reachable": None,
        "agent_status_code": None,
        "agent_error": None,
        "plan_allowed_actions": ["open_url", "wait"],
        "plan_max_steps": 25,
    })

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user
            session.add(
                models.OAuthAccount(
                    provider="google",
                    user_id=user.id,
                    access_token_enc="token",
                    refresh_token_enc=None,
                    scopes=["calendar"],
                    created_at=datetime.utcnow(),
                )
            )
            session.add(
                models.HomeAssistantConfig(
                    user_id=user.id,
                    base_url="http://ha.local",
                    token_enc="token",
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
            session.add(
                models.BrokerAccount(
                    user_id=user.id,
                    provider="paper",
                    token_enc="token",
                    capabilities=["trade"],
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
            )
            device = models.Device(
                user_id=user.id,
                name="Desk",
                device_type="pi_cam",
                created_at=datetime.utcnow(),
            )
            session.add(device)
            session.flush()
            session.add(
                models.DeviceToken(
                    device_id=device.id,
                    token_hash="hash",
                    scopes=["hud:read"],
                    created_at=datetime.utcnow(),
                )
            )
            session.commit()

        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        assert payload["service_health"]["api"] == "ok"
        assert payload["connectors"]["google"] is True
        assert payload["connectors"]["home_assistant"] is True
        assert payload["connectors"]["alexa"] is True
        assert payload["connectors"]["maps"] is False
        assert payload["connectors"]["broker"] is True
        assert payload["device_tokens"]["count"] == 1
        assert payload["rate_limiting"]["enabled"] is True
        assert "maps" in payload["missing"]
        assert payload["wakeword"]["window_seconds"] == 15
        assert "pc_control" in payload
        assert payload["pc_control"]["configured"] is False
        assert payload["pc_control"]["plan_max_steps"] == 25
        assert "fallback" in payload["pc_control"]
        readiness = payload.get("autonomy_operational_readiness") or payload.get("readiness")
        assert readiness is not None, payload
        assert "kpis" in readiness
        assert "alerts" in readiness
        assert "release_gates" in readiness
        assert readiness["kpis"]["window_hours"] == 24
        assert isinstance(readiness["kpis"]["failed_actions"], int)
        assert isinstance(readiness["kpis"]["unnecessary_questions"], int)
        assert isinstance(readiness["kpis"]["time_saved_minutes"], int)
        assert isinstance(readiness["kpis"]["usage_rate_per_hour"], float)
        assert isinstance(readiness["kpis"]["clarification_signals_total"], int)
        assert isinstance(readiness["kpis"]["clarification_uncertain_share"], float)
        assert isinstance(readiness["kpis"]["clarification_bias_active"], bool)
        assert isinstance(readiness["kpis"]["implicit_policy_adaptive_forced_ask_24h"], int)
        assert isinstance(readiness["kpis"]["implicit_policy_uncertain_forced_ask_24h"], int)
        assert isinstance(readiness["kpis"]["adaptive_policy_enabled"], bool)
        assert isinstance(readiness["kpis"]["adaptive_policy_delta_threshold"], float)
        assert isinstance(readiness["kpis"]["adaptive_policy_relax_min_total"], int)
        assert readiness["kpis"]["adaptive_policy_enabled"] is False
        assert readiness["kpis"]["adaptive_policy_delta_threshold"] == -0.2
        assert isinstance(readiness["alerts"], list)
        assert isinstance(readiness["release_gates"]["pass"], bool)
        assert len(readiness["release_gates"]["checks"]) == 5
        assert isinstance(readiness["kpis"]["pc_control_fallback_active"], bool)
        assert isinstance(readiness["kpis"]["pc_control_fallback_lock_level"], int)
        assert isinstance(readiness["kpis"]["pc_control_fallback_lock_remaining_seconds"], int)
        tuning = readiness["adaptive_tuning"]
        assert isinstance(tuning["target_profile"], str)
        assert isinstance(tuning["confidence"], float)
        assert isinstance(tuning["reason"], str)
        assert isinstance(tuning["recommended_env"], dict)
        assert "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD" in tuning["recommended_env"]


def test_diagnostics_flags_pc_control_agent_unreachable(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setattr("app.diagnostics._pc_control_status", lambda: {
        "configured": True,
        "agent_url": "http://host.docker.internal:8765",
        "agent_reachable": False,
        "agent_status_code": 502,
        "agent_error": "health_status_502",
        "plan_allowed_actions": ["open_url", "wait"],
        "plan_max_steps": 25,
    })

    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        readiness = payload.get("autonomy_operational_readiness") or {}
        alerts = readiness.get("alerts") or []
        assert "pc_control_agent_unreachable" in alerts
        checks = readiness.get("release_gates", {}).get("checks", [])
        pc_check = next((item for item in checks if item.get("name") == "pc_control_agent_reachable_if_configured"), None)
        assert pc_check is not None
        assert pc_check.get("passed") is False


def test_diagnostics_flags_pc_control_fallback_active(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setattr("app.diagnostics._pc_control_status", lambda: {
        "configured": True,
        "agent_url": "http://host.docker.internal:8765",
        "agent_reachable": True,
        "agent_status_code": 200,
        "agent_error": None,
        "plan_allowed_actions": ["open_url", "wait"],
        "plan_max_steps": 25,
    })

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            session.add(
                models.Setting(
                    key=f"pc_control_exec_health:{user.id}",
                    value='{"failures":[9999999999],"lock_until":9999999999,"lock_level":2}',
                )
            )
            session.commit()

        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        readiness = payload.get("autonomy_operational_readiness") or {}
        alerts = readiness.get("alerts") or []
        assert "pc_control_fallback_active" in alerts
        checks = readiness.get("release_gates", {}).get("checks", [])
        fallback_check = next(
            (item for item in checks if item.get("name") == "pc_control_fallback_inactive_if_configured"),
            None,
        )
        assert fallback_check is not None
        assert fallback_check.get("passed") is False


def test_diagnostics_auto_recovers_pc_control_fallback_after_stable_probe(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setenv("PC_CONTROL_FALLBACK_PROBE_RECOVER_SUCCESSES", "2")
    monkeypatch.setattr("app.diagnostics._pc_control_status", lambda: {
        "configured": True,
        "agent_url": "http://host.docker.internal:8765",
        "agent_reachable": True,
        "agent_status_code": 200,
        "agent_error": None,
        "plan_allowed_actions": ["open_url", "wait"],
        "plan_max_steps": 25,
    })

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            session.add(
                models.Setting(
                    key=f"pc_control_exec_health:{user.id}",
                    value='{"failures":[9999999999],"lock_until":9999999999,"lock_level":2,"success_streak":0}',
                )
            )
            session.commit()

        first = client.get("/diagnostics", headers=headers)
        assert first.status_code == 200
        first_body = first.json()
        assert first_body["pc_control"]["fallback"]["fallback_active"] is True
        assert int(first_body["pc_control"]["fallback"]["probe_success_streak"] or 0) == 1

        second = client.get("/diagnostics", headers=headers)
        assert second.status_code == 200
        second_body = second.json()
        assert second_body["pc_control"]["fallback"]["fallback_active"] is False
        assert int(second_body["pc_control"]["fallback"]["probe_success_streak"] or 0) == 2

def test_systemstatus_voice_command() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/assistant/command",
            headers=headers,
            json={"text": "Jarvis, Systemstatus", "channel": "voice", "push_to_talk": True},
        )
        assert response.status_code == 200
        body = response.json()
        assert "System" in body["text"]


def test_diagnostics_emits_adaptive_policy_hud_card_with_dedupe() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            today = datetime.utcnow().date().isoformat()
            key = f"assistant_implicit_policy_daily:{user.id}:implicit_followup"
            payload = {
                today: {
                    "ask_forced": 0,
                    "off_blocked": 0,
                    "uncertain_forced_ask": 1,
                    "adaptive_forced_ask": 2,
                }
            }
            session.add(models.Setting(key=key, value=json.dumps(payload, separators=(",", ":"))))
            session.commit()

        first = client.get("/diagnostics", headers=headers)
        assert first.status_code == 200
        second = client.get("/diagnostics", headers=headers)
        assert second.status_code == 200

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            cards = (
                session.query(models.HudCard)
                .filter(
                    models.HudCard.user_id == user.id,
                    models.HudCard.card_type == "adaptive_policy_trend",
                    models.HudCard.status == models.HudCardStatus.ACTIVE,
                )
                .all()
            )
            assert len(cards) == 1
            payload = cards[0].payload_json or {}
            assert int(payload.get("adaptive_forced_ask_24h", 0) or 0) >= 2


def test_diagnostics_recommends_strict_profile_under_high_adaptive_forcing(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setenv("JARVIS_ADAPTIVE_POLICY_ENABLED", "true")

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            today = datetime.utcnow().date().isoformat()
            key = f"assistant_implicit_policy_daily:{user.id}:implicit_followup"
            payload = {
                today: {
                    "ask_forced": 0,
                    "off_blocked": 0,
                    "uncertain_forced_ask": 1,
                    "adaptive_forced_ask": 7,
                }
            }
            session.add(models.Setting(key=key, value=json.dumps(payload, separators=(",", ":"))))
            for idx in range(6):
                session.add(
                    models.AuditLog(
                        actor_id=user.id,
                        action=f"assistant_cmd:{idx}",
                        path="/assistant/command",
                        method="POST",
                    )
                )
            session.commit()

        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        payload = response.json()
        readiness = payload.get("autonomy_operational_readiness") or payload.get("readiness")
        assert readiness is not None, payload
        tuning = readiness["adaptive_tuning"]
        assert tuning["target_profile"] == "strict_safety"
        assert tuning["recommended_env"]["JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD"] == "-0.05"


def test_apply_adaptive_policy_recommendation_persists_runtime_overrides() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            today = datetime.utcnow().date().isoformat()
            key = f"assistant_implicit_policy_daily:{user.id}:implicit_followup"
            payload = {
                today: {
                    "ask_forced": 0,
                    "off_blocked": 0,
                    "uncertain_forced_ask": 1,
                    "adaptive_forced_ask": 8,
                }
            }
            session.add(models.Setting(key=key, value=json.dumps(payload, separators=(",", ":"))))
            session.commit()

        apply_response = client.post("/diagnostics/adaptive-policy/apply", headers=headers)
        assert apply_response.status_code == 200
        body = apply_response.json()
        assert body["status"] == "applied"
        applied_env = body.get("applied_env") or {}
        assert "JARVIS_ADAPTIVE_POLICY_ENABLED" in applied_env
        assert "JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD" in applied_env

        with get_session() as session:
            enabled = (
                session.query(models.Setting)
                .filter(models.Setting.key == "runtime_env:JARVIS_ADAPTIVE_POLICY_ENABLED")
                .first()
            )
            delta = (
                session.query(models.Setting)
                .filter(models.Setting.key == "runtime_env:JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD")
                .first()
            )
            assert enabled is not None
            assert enabled.value == str(applied_env["JARVIS_ADAPTIVE_POLICY_ENABLED"])
            assert delta is not None
            assert delta.value == str(applied_env["JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD"])


def test_reset_adaptive_policy_recommendation_removes_runtime_overrides() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            session.add(models.Setting(key="runtime_env:JARVIS_ADAPTIVE_POLICY_ENABLED", value="true"))
            session.add(models.Setting(key="runtime_env:JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD", value="-0.05"))
            session.commit()

        reset_response = client.post("/diagnostics/adaptive-policy/reset", headers=headers)
        assert reset_response.status_code == 200
        body = reset_response.json()
        assert body["status"] == "reset"
        assert int(body["removed"]) >= 2

        with get_session() as session:
            enabled = (
                session.query(models.Setting)
                .filter(models.Setting.key == "runtime_env:JARVIS_ADAPTIVE_POLICY_ENABLED")
                .first()
            )
            delta = (
                session.query(models.Setting)
                .filter(models.Setting.key == "runtime_env:JARVIS_ADAPTIVE_POLICY_DELTA_THRESHOLD")
                .first()
            )
            assert enabled is None
            assert delta is None


def test_diagnostics_includes_adaptive_auto_review_snapshot() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            payload = {
                "status": "applied",
                "target_profile": "strict_safety",
                "confidence": 0.82,
                "auto_apply_enabled": True,
                "applied_keys": 2,
                "reason": "Frequent adaptive forcing.",
                "reviewed_at": "2026-03-07T10:00:00",
            }
            session.add(
                models.Setting(
                    key=f"adaptive_policy_auto_review_last:{user.id}",
                    value=json.dumps(payload, separators=(",", ":")),
                )
            )
            session.commit()

        response = client.get("/diagnostics", headers=headers)
        assert response.status_code == 200
        body = response.json()
        readiness = body.get("autonomy_operational_readiness") or {}
        snapshot = readiness.get("adaptive_auto_review") or {}
        assert snapshot.get("status") == "applied"
        assert snapshot.get("target_profile") == "strict_safety"
        assert float(snapshot.get("confidence") or 0.0) == 0.82
        assert snapshot.get("auto_apply_enabled") is True
        assert int(snapshot.get("applied_keys") or 0) == 2


def test_run_adaptive_policy_review_now_queues_when_celery_enabled(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setenv("JARVIS_DISABLE_CELERY", "false")
    sent: list[tuple[str, tuple]] = []

    def _fake_send_task(name: str, args=None, kwargs=None):
        sent.append((name, tuple(args or [])))
        return None

    monkeypatch.setattr("app.routers.diagnostics.celery_app.send_task", _fake_send_task)

    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post("/diagnostics/adaptive-policy/review-now", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "queued"
        assert body["task"] == "worker.adaptive_policy_auto_review"
        assert sent and sent[0][0] == "worker.adaptive_policy_auto_review"


def test_run_adaptive_policy_review_now_reports_disabled(monkeypatch) -> None:
    _reset_db()
    monkeypatch.setenv("JARVIS_DISABLE_CELERY", "true")

    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post("/diagnostics/adaptive-policy/review-now", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "disabled"
        assert body["task"] == "worker.adaptive_policy_auto_review"


def test_reset_pc_control_fallback_state_endpoint() -> None:
    _reset_db()

    with TestClient(app) as client:
        headers = _auth_headers(client)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            assert user is not None
            session.add(
                models.Setting(
                    key=f"pc_control_exec_health:{user.id}",
                    value='{"failures":[1,2,3],"lock_until":9999999999}',
                )
            )
            session.commit()

        response = client.post("/diagnostics/pc-control/fallback/reset", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "reset"

        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == "diag@example.com").first()
            row = session.query(models.Setting).filter(models.Setting.key == f"pc_control_exec_health:{user.id}").first()
            assert row is None

