import os

TEST_DB_PATH = os.path.abspath("./test_context_fusion_engine.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_context_fusion_engine.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from fastapi.testclient import TestClient

from app.main import app
from libs.core import embedding, models
from libs.core.database import get_session


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_two_step_email_flow_resolves_draft(monkeypatch):
    calls = {"idx": 0}

    def _fake_llm(*_args, **_kwargs):
        calls["idx"] += 1
        if calls["idx"] == 1:
            return (
                '{"intent":"email_draft","confidence":0.95,"domain":"email","action":"draft_reply",'
                '"args":{"to":["max@example.com"],"subject":"Re: Update","body":"Das Update ist fertig."},"requires_followup":false}'
            )
        return "not json"

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        headers = _auth_headers(client, "ctx-email@example.com")
        first = client.post("/assistant-command", headers=headers, json={"text": "Entwurf an Max"})
        assert first.status_code == 200
        first_spec = (first.json().get("goal_payload") or {}).get("action_spec") or {}
        assert first_spec.get("action") == "draft_reply"

        second = client.post("/assistant-command", headers=headers, json={"text": "schick das"})
        assert second.status_code == 200
        assert "Approval requested" in (second.json().get("report_md") or "")
        second_spec = (second.json().get("goal_payload") or {}).get("action_spec") or {}
        assert second_spec.get("action") == "send"
        assert second_spec.get("args", {}).get("to") == ["max@example.com"]
        assert str(second_spec.get("args", {}).get("draft_id") or "").startswith("draft-")


def test_file_ambiguity_ranks_correctly(monkeypatch):
    structured = (
        '{"intent":"open_file","confidence":0.93,"domain":"files","action":"open",'
        '"args":{"path":"report.pdf"},"requires_followup":false}'
    )

    def _fake_llm(*_args, **_kwargs):
        return structured

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        email = "ctx-files@example.com"
        headers = _auth_headers(client, email)
        with get_session() as session:
            user = session.query(models.User).filter(models.User.email == email).first()
            a1 = models.FileAsset(
                sha256="a" * 64,
                original_path="/docs/finance/report.pdf",
                stored_path="/vault/a",
                mime="application/pdf",
                size=10,
                owner_user_id=user.id,
            )
            a2 = models.FileAsset(
                sha256="b" * 64,
                original_path="/docs/travel/report.pdf",
                stored_path="/vault/b",
                mime="application/pdf",
                size=10,
                owner_user_id=user.id,
            )
            session.add_all([a1, a2])
            session.flush()
            session.add(
                models.FileEmbedding(
                    asset_id=a1.id,
                    embedding_vector=embedding.embed_text("budget finance quarterly"),
                )
            )
            session.add(
                models.FileEmbedding(
                    asset_id=a2.id,
                    embedding_vector=embedding.embed_text("travel holidays booking"),
                )
            )

        response = client.post("/assistant-command", headers=headers, json={"text": "open report pdf about budget"})
        assert response.status_code == 200
        spec = (response.json().get("goal_payload") or {}).get("action_spec") or {}
        assert spec.get("args", {}).get("path", "").endswith("/docs/finance/report.pdf")


def test_trading_optimize_reuses_strategy_id(monkeypatch):
    calls = {"idx": 0}

    def _fake_llm(*_args, **_kwargs):
        calls["idx"] += 1
        if calls["idx"] == 1:
            return (
                '{"intent":"trade_backtest","confidence":0.9,"domain":"trading","action":"backtest",'
                '"args":{"symbol":"BTC-EUR","strategy_id":42},"requires_followup":false}'
            )
        return (
            '{"intent":"trade_optimize","confidence":0.92,"domain":"trading","action":"optimize",'
            '"args":{"symbol":"BTC-EUR"},"requires_followup":false}'
        )

    monkeypatch.setattr("app.routers.assistant_command.local_llm.generate_response", _fake_llm)

    with TestClient(app) as client:
        headers = _auth_headers(client, "ctx-trading@example.com")
        first = client.post("/assistant-command", headers=headers, json={"text": "run backtest BTC-EUR strategy 42"})
        assert first.status_code == 200
        first_spec = (first.json().get("goal_payload") or {}).get("action_spec") or {}
        assert first_spec.get("args", {}).get("strategy_id") == 42

        second = client.post("/assistant-command", headers=headers, json={"text": "optimize it"})
        assert second.status_code == 200
        second_spec = (second.json().get("goal_payload") or {}).get("action_spec") or {}
        assert second_spec.get("action") == "optimize"
        assert second_spec.get("args", {}).get("strategy_id") == 42
