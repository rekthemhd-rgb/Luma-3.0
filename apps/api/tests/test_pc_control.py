import os

TEST_DB_PATH = os.path.abspath("./test_pc_control.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_pc_control.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient
from fastapi import HTTPException

from app.main import app
from app.routers import pc_control as pc_control_router


def _auth_headers(client: TestClient, email: str = "pc@example.com") -> dict:
    client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def setup_function() -> None:
    pc_control_router._REQUEST_LOG.clear()


def test_pc_control_request_creates_pending_approval() -> None:
    with TestClient(app) as client:
        headers = _auth_headers(client)
        response = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "move", "params": {"x": 300, "y": 200}},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "pending_approval"
        assert body["action_type"] == "pc_control_action"

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pending = approvals.json()
        assert any(item.get("action_type") == "pc_control_action" for item in pending)


def test_pc_control_approval_executes_agent_call(monkeypatch) -> None:
    calls: list[dict] = []

    def _fake_execute(session, user, payload, *, source):
        calls.append({"payload": payload, "source": source, "user_id": user.id})
        return {"status": "executed"}

    monkeypatch.setattr("app.routers.approvals.execute_pc_control_action", _fake_execute)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-approve@example.com")
        request_res = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "type", "params": {"text": "hello"}},
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])

        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200
        body = approve_res.json()
        assert body["status"] == "approved"
        assert calls
        assert calls[0]["payload"]["action"] == "type"

        cards_res = client.get("/hud/cards", headers=headers)
        assert cards_res.status_code == 200
        cards = cards_res.json()
        pc_cards = [card for card in cards if card.get("card_type") == "pc_control_action"]
        assert pc_cards
        payload = pc_cards[0].get("payload_json") or {}
        assert payload.get("title") == "PC action executed"


def test_pc_control_plan_request_creates_pending_approval() -> None:
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-plan@example.com")
        response = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={"steps": [{"action": "open_url", "params": {"url": "https://example.com"}}]},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "pending_approval"
        assert body["action_type"] == "pc_control_plan"

        approvals = client.get("/approvals/pending", headers=headers)
        assert approvals.status_code == 200
        pending = approvals.json()
        assert any(item.get("action_type") == "pc_control_plan" for item in pending)


def test_pc_control_plan_approval_executes_plan(monkeypatch) -> None:
    calls: list[dict] = []

    def _fake_execute_plan(session, user, payload, *, source):
        calls.append({"payload": payload, "source": source, "user_id": user.id})
        return {"status": "executed", "steps": [{"index": 0, "status": "executed"}]}

    monkeypatch.setattr("app.routers.approvals.execute_pc_control_plan", _fake_execute_plan)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-plan-approve@example.com")
        request_res = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={"steps": [{"action": "type", "params": {"text": "hello"}}]},
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])

        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200
        assert calls
        assert calls[0]["payload"]["steps"][0]["action"] == "type"


def test_pc_control_state_reads_agent_snapshot(monkeypatch) -> None:
    def _fake_state(session, user, *, source):
        assert source == "/pc-control/state"
        return {
            "status": "ok",
            "pointer": {"x": 100, "y": 220},
            "screen": {"width": 1920, "height": 1080},
            "foreground_window_title": "Browser",
        }

    monkeypatch.setattr("app.routers.pc_control.query_pc_control_state", _fake_state)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-state@example.com")
        response = client.get("/pc-control/state", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["pointer"]["x"] == 100


def test_pc_control_health_reports_missing_config(monkeypatch) -> None:
    monkeypatch.delenv("PC_CONTROL_AGENT_URL", raising=False)
    monkeypatch.delenv("PC_CONTROL_AGENT_TOKEN", raising=False)
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-health-missing@example.com")
        response = client.get("/pc-control/health", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["configured"] is False
        assert body["reachable"] is False
        assert body["status"] == "missing_config"


def test_pc_control_health_reports_ok(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.routers.pc_control.check_pc_control_agent_health",
        lambda: {"configured": True, "reachable": True, "status": "ok"},
    )
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-health-ok@example.com")
        response = client.get("/pc-control/health", headers=headers)
        assert response.status_code == 200
        body = response.json()
        assert body["configured"] is True
        assert body["reachable"] is True
        assert body["status"] == "ok"


def test_pc_control_plan_simulate_returns_simulated(monkeypatch) -> None:
    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-sim@example.com")
        response = client.post(
            "/pc-control/plan/simulate",
            headers=headers,
            json={"steps": [{"action": "open_url", "params": {"url": "https://example.com"}}]},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "simulated"
        assert body["steps"][0]["status"] == "simulated"


def test_pc_control_plan_execute_uses_rollback_on_failure(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def _fake_agent_execute(action: str, params: dict) -> dict:
        calls.append((action, params))
        if action == "type":
            raise HTTPException(status_code=502, detail="typing failed")
        return {"status": "executed", "action": action}

    monkeypatch.setattr("app.pc_control._agent_execute", _fake_agent_execute)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-rollback@example.com")
        request_res = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={
                "steps": [
                    {
                        "action": "open_url",
                        "params": {"url": "https://example.com"},
                        "rollback": {"action": "hotkey", "params": {"keys": ["alt", "left"]}},
                    },
                    {"action": "type", "params": {"text": "boom"}},
                ]
            },
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])
        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200

        assert ("open_url", {"url": "https://example.com"}) in calls
        assert ("type", {"text": "boom"}) in calls
        assert ("hotkey", {"keys": ["alt", "left"]}) in calls


def test_pc_control_plan_precondition_failure_blocks_execution(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def _fake_agent_execute(action: str, params: dict) -> dict:
        calls.append((action, params))
        return {"status": "executed", "action": action}

    def _fake_agent_state() -> dict:
        return {
            "status": "ok",
            "pointer": {"x": 20, "y": 20},
            "screen": {"width": 1920, "height": 1080},
            "foreground_window_title": "Mail",
        }

    monkeypatch.setattr("app.pc_control._agent_execute", _fake_agent_execute)
    monkeypatch.setattr("app.pc_control._agent_get_state", _fake_agent_state)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-precond-fail@example.com")
        request_res = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={
                "steps": [
                    {
                        "action": "open_url",
                        "params": {"url": "https://example.com"},
                        "preconditions": {"window_title_contains": "Browser"},
                    }
                ]
            },
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])
        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200
        assert not calls


def test_pc_control_plan_precondition_success_executes(monkeypatch) -> None:
    calls: list[tuple[str, dict]] = []

    def _fake_agent_execute(action: str, params: dict) -> dict:
        calls.append((action, params))
        return {"status": "executed", "action": action}

    def _fake_agent_state() -> dict:
        return {
            "status": "ok",
            "pointer": {"x": 200, "y": 250},
            "screen": {"width": 1920, "height": 1080},
            "foreground_window_title": "Browser - Dashboard",
        }

    monkeypatch.setattr("app.pc_control._agent_execute", _fake_agent_execute)
    monkeypatch.setattr("app.pc_control._agent_get_state", _fake_agent_state)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-precond-pass@example.com")
        request_res = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={
                "steps": [
                    {
                        "action": "open_url",
                        "params": {"url": "https://example.com"},
                        "preconditions": {
                            "window_title_contains": "Browser",
                            "pointer_within": {"x_min": 100, "x_max": 500, "y_min": 100, "y_max": 500},
                        },
                    }
                ]
            },
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])
        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200
        assert ("open_url", {"url": "https://example.com"}) in calls


def test_pc_control_request_rate_limited(monkeypatch) -> None:
    monkeypatch.setenv("PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS", "120")
    monkeypatch.setenv("PC_CONTROL_RATE_LIMIT_COUNT", "1")
    monkeypatch.setenv("PC_CONTROL_DAILY_MAX_REQUESTS", "120")

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-rate-limit@example.com")
        first = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "move", "params": {"x": 1, "y": 2}},
        )
        assert first.status_code == 200
        second = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "move", "params": {"x": 3, "y": 4}},
        )
        assert second.status_code == 429
        assert "rate limit exceeded" in str(second.json().get("detail", "")).lower()


def test_pc_control_request_daily_cap_enforced(monkeypatch) -> None:
    monkeypatch.setenv("PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS", "1")
    monkeypatch.setenv("PC_CONTROL_RATE_LIMIT_COUNT", "20")
    monkeypatch.setenv("PC_CONTROL_DAILY_MAX_REQUESTS", "1")

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-daily-cap@example.com")
        first = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "move", "params": {"x": 10, "y": 20}},
        )
        assert first.status_code == 200
        second = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={"steps": [{"action": "wait", "params": {"ms": 200}}]},
        )
        assert second.status_code == 429
        assert "daily cap reached" in str(second.json().get("detail", "")).lower()


def test_pc_control_plan_partial_failure_records_fallback_state(monkeypatch) -> None:
    fallback_calls: list[bool] = []

    def _fake_execute_plan(session, user, payload, *, source):
        return {"status": "partial_failed", "steps": [{"index": 0, "status": "failed"}]}

    def _fake_record(session, user_id: int, *, success: bool):
        fallback_calls.append(success)
        return {"fallback_active": not success}

    monkeypatch.setattr("app.routers.approvals.execute_pc_control_plan", _fake_execute_plan)
    monkeypatch.setattr("app.routers.approvals.record_pc_control_execution_result", _fake_record)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-plan-fallback@example.com")
        req = client.post(
            "/pc-control/plan/request",
            headers=headers,
            json={"steps": [{"action": "wait", "params": {"ms": 100}}]},
        )
        assert req.status_code == 200
        approval_id = int(req.json()["approval_id"])
        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve.status_code == 200
        assert fallback_calls
        assert fallback_calls[-1] is False


def test_pc_control_approval_hud_marks_fallback_recovery(monkeypatch) -> None:
    def _fake_execute(session, user, payload, *, source):
        return {"status": "executed"}

    def _fake_record(session, user_id: int, *, success: bool):
        return {"fallback_active": False}

    monkeypatch.setattr("app.routers.approvals.execute_pc_control_action", _fake_execute)
    monkeypatch.setattr("app.routers.approvals.is_pc_control_fallback_active", lambda *_args, **_kwargs: True)
    monkeypatch.setattr("app.routers.approvals.record_pc_control_execution_result", _fake_record)

    with TestClient(app) as client:
        headers = _auth_headers(client, "pc-fallback-recover@example.com")
        request_res = client.post(
            "/pc-control/request",
            headers=headers,
            json={"action": "open_url", "params": {"url": "https://example.com"}},
        )
        assert request_res.status_code == 200
        approval_id = int(request_res.json()["approval_id"])

        approve_res = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
        assert approve_res.status_code == 200
        approve_body = approve_res.json()
        feedback = approve_body.get("execution_feedback") or {}
        assert feedback.get("kind") == "pc_control_action"
        assert feedback.get("fallback_recovered") is True
        assert feedback.get("fallback_active") is False

        cards_res = client.get("/hud/cards", headers=headers)
        assert cards_res.status_code == 200
        cards = cards_res.json()
        pc_cards = [card for card in cards if card.get("card_type") == "pc_control_action"]
        assert pc_cards
        payload = pc_cards[0].get("payload_json") or {}
        detail = str(payload.get("detail") or "").lower()
        assert payload.get("fallback_recovered") is True
        assert "fallback recovered" in detail
