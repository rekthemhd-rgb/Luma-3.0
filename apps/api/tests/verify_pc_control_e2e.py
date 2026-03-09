import os
import base64
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
ROOT = HERE.parents[3]
API_ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

os.environ["DATABASE_URL"] = "sqlite+pysqlite:///./verify_pc_control_e2e.db"
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")
os.environ.setdefault("RATE_LIMIT_BACKEND", "memory")
os.environ.setdefault("EVENTS_STREAM_BACKEND", "memory")
os.environ.setdefault(
    "JARVIS_MASTER_KEY",
    base64.b64encode(b"0123456789abcdef0123456789abcdef").decode("utf-8"),
)

from fastapi.testclient import TestClient

from app.main import app
from app.routers import approvals as approvals_router
from app.routers import pc_control as pc_control_router
from libs.core.database import Base, engine


def _reset_db() -> None:
    db_file = Path("./verify_pc_control_e2e.db")
    if db_file.exists():
        db_file.unlink()
    Base.metadata.create_all(bind=engine)
    pc_control_router._REQUEST_LOG.clear()


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    reg = client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    assert reg.status_code == 200
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    _reset_db()

    old_exec = approvals_router.execute_pc_control_action
    old_state = pc_control_router.query_pc_control_state
    calls: list[dict] = []

    def _fake_exec(session, user, payload, *, source):
        calls.append({"user_id": user.id, "payload": payload, "source": source})
        return {"status": "executed"}

    def _fake_state(session, user, *, source):
        return {
            "status": "ok",
            "pointer": {"x": 101, "y": 202},
            "screen": {"width": 1920, "height": 1080},
            "foreground_window_title": "Verify Window",
        }

    approvals_router.execute_pc_control_action = _fake_exec
    pc_control_router.query_pc_control_state = _fake_state

    try:
        with TestClient(app) as client:
            print("1) approve flow for single pc action")
            os.environ["PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS"] = "60"
            os.environ["PC_CONTROL_RATE_LIMIT_COUNT"] = "20"
            os.environ["PC_CONTROL_DAILY_MAX_REQUESTS"] = "120"
            headers = _auth_headers(client, "verify-pc-e2e@example.com")
            req = client.post(
                "/pc-control/request",
                headers=headers,
                json={"action": "open_url", "params": {"url": "https://example.com"}},
            )
            assert req.status_code == 200
            approval_id = int(req.json()["approval_id"])
            approve = client.post(f"/approvals/{approval_id}/approve", headers=headers, json={})
            assert approve.status_code == 200
            assert calls and calls[0]["payload"]["action"] == "open_url"

            print("2) simulate plan endpoint")
            sim = client.post(
                "/pc-control/plan/simulate",
                headers=headers,
                json={"steps": [{"action": "wait", "params": {"ms": 200}}]},
            )
            assert sim.status_code == 200
            assert sim.json().get("status") == "simulated"

            print("3) state endpoint")
            state = client.get("/pc-control/state", headers=headers)
            assert state.status_code == 200
            assert state.json().get("foreground_window_title") == "Verify Window"

            print("4) burst rate limit enforced")
            pc_control_router._REQUEST_LOG.clear()
            os.environ["PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS"] = "120"
            os.environ["PC_CONTROL_RATE_LIMIT_COUNT"] = "1"
            os.environ["PC_CONTROL_DAILY_MAX_REQUESTS"] = "120"
            first = client.post(
                "/pc-control/request",
                headers=headers,
                json={"action": "move", "params": {"x": 11, "y": 12}},
            )
            assert first.status_code == 200
            second = client.post(
                "/pc-control/request",
                headers=headers,
                json={"action": "move", "params": {"x": 13, "y": 14}},
            )
            assert second.status_code == 429

            print("5) daily cap enforced")
            pc_control_router._REQUEST_LOG.clear()
            os.environ["PC_CONTROL_RATE_LIMIT_WINDOW_SECONDS"] = "1"
            os.environ["PC_CONTROL_RATE_LIMIT_COUNT"] = "20"
            os.environ["PC_CONTROL_DAILY_MAX_REQUESTS"] = "1"
            daily_headers = _auth_headers(client, "verify-pc-e2e-cap@example.com")
            cap_first = client.post(
                "/pc-control/request",
                headers=daily_headers,
                json={"action": "move", "params": {"x": 1, "y": 1}},
            )
            assert cap_first.status_code == 200
            cap_second = client.post(
                "/pc-control/plan/request",
                headers=daily_headers,
                json={"steps": [{"action": "wait", "params": {"ms": 100}}]},
            )
            assert cap_second.status_code == 429

            print("6) diagnostics exposes pc_control block")
            diag = client.get("/diagnostics", headers=headers)
            assert diag.status_code == 200
            payload = diag.json()
            pc = payload.get("pc_control") or {}
            assert "configured" in pc
            assert "plan_allowed_actions" in pc
            assert "daily_max_requests" in pc
    finally:
        approvals_router.execute_pc_control_action = old_exec
        pc_control_router.query_pc_control_state = old_state

    print("verify_pc_control_e2e: PASS")


if __name__ == "__main__":
    main()
