import os

TEST_DB_PATH = os.path.abspath("./test_trading.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_trading.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app
from app.routers import trading as trading_router
from libs.core.finance_tools import PriceBar


class FakeFinanceTool:
    def prices(self, ticker: str, range: str):
        return [
            PriceBar(date="2025-01-01", open=100, high=110, low=95, close=105, volume=1000000),
            PriceBar(date="2025-01-02", open=105, high=112, low=104, close=110, volume=900000),
            PriceBar(date="2025-01-03", open=110, high=115, low=108, close=113, volume=950000),
        ]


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


def test_trade_proposal_enforces_position_size_limit():
    app.dependency_overrides[trading_router._get_finance_tool_dep] = lambda: FakeFinanceTool()
    with TestClient(app) as client:
        headers = _auth_headers(client, "trade-limit@example.com")
        client.patch(
            "/trading/config",
            headers=headers,
            json={"max_position_size": 1},
        )
        response = client.post(
            "/trading/proposals",
            headers=headers,
            json={
                "instrument": "AAPL",
                "side": "buy",
                "order_type": "limit",
                "limit_price": 100,
                "size": 10,
                "thesis": "Momentum breakout",
                "entry": "Buy above 100",
                "exit": "Sell at 110 or stop at 95",
                "risk_limits": "Stop at 95, risk 2%",
                "confidence": 0.6,
                "uncertainty": "Earnings volatility",
            },
        )
        assert response.status_code == 400
    app.dependency_overrides.clear()


def test_trade_approval_creates_execution():
    app.dependency_overrides[trading_router._get_finance_tool_dep] = lambda: FakeFinanceTool()
    with TestClient(app) as client:
        headers = _auth_headers(client, "trade-approve@example.com")
        response = client.post(
            "/trading/proposals",
            headers=headers,
            json={
                "instrument": "MSFT",
                "side": "buy",
                "order_type": "limit",
                "limit_price": 200,
                "size": 2,
                "thesis": "Earnings strength",
                "entry": "Buy near support",
                "exit": "Trim into 10% gain",
                "risk_limits": "Stop 5% below entry",
                "confidence": 0.7,
                "uncertainty": "Macro headlines",
            },
        )
        assert response.status_code == 200
        proposal_id = response.json()["id"]

        approval = client.post(
            f"/trading/proposals/{proposal_id}/request-approval",
            headers=headers,
            json={"explicit_command": True},
        )
        assert approval.status_code == 200
        approval_id = approval.json()["approval_id"]

        approve = client.post(f"/approvals/{approval_id}/approve", headers=headers)
        assert approve.status_code == 200

        executions = client.get("/trading/executions", headers=headers)
        assert executions.status_code == 200
        payload = executions.json()
        assert payload
        assert payload[0]["proposal_id"] == proposal_id
        assert payload[0]["placed_at"] is not None
        assert datetime.fromisoformat(payload[0]["created_at"])

        positions = client.get("/trading/positions", headers=headers)
        assert positions.status_code == 200
        assert positions.json()[0]["instrument"] == "MSFT"
    app.dependency_overrides.clear()


def test_trade_approval_requires_explicit_command():
    app.dependency_overrides[trading_router._get_finance_tool_dep] = lambda: FakeFinanceTool()
    with TestClient(app) as client:
        headers = _auth_headers(client, "trade-explicit@example.com")
        response = client.post(
            "/trading/proposals",
            headers=headers,
            json={
                "instrument": "TSLA",
                "side": "buy",
                "order_type": "limit",
                "limit_price": 250,
                "size": 1,
                "thesis": "Range breakout",
                "entry": "Buy above 250",
                "exit": "Sell at 280 or stop at 235",
                "risk_limits": "Stop 6% below entry",
                "confidence": 0.55,
                "uncertainty": "Volatility",
            },
        )
        assert response.status_code == 200
        proposal_id = response.json()["id"]

        approval = client.post(
            f"/trading/proposals/{proposal_id}/request-approval",
            headers=headers,
            json={"explicit_command": False},
        )
        assert approval.status_code == 400
    app.dependency_overrides.clear()


def test_broker_blocks_live_trading():
    from libs.core.broker_tools import IBKRPaperClient

    broker = IBKRPaperClient()
    try:
        broker.place_order({"instrument": "AAPL", "live_enabled": True})
        assert False, "Expected live trade to be blocked"
    except RuntimeError as exc:
        assert "Live trading disabled" in str(exc)


def test_strategy_based_proposal_generates_trade_plan():
    app.dependency_overrides[trading_router._get_finance_tool_dep] = lambda: FakeFinanceTool()
    with TestClient(app) as client:
        headers = _auth_headers(client, "strategy@example.com")
        strategy = client.post(
            "/trading/strategies",
            headers=headers,
            json={"name": "Trend", "rules_json": {"strategy_type": "trend_following"}},
        )
        assert strategy.status_code == 200
        strategy_id = strategy.json()["id"]
        response = client.post(
            "/trading/proposals",
            headers=headers,
            json={
                "strategy_id": strategy_id,
                "instrument": "SPY",
                "side": "buy",
                "order_type": "limit",
                "limit_price": 450,
                "thesis": "Fallback thesis",
                "entry": "Fallback entry",
                "exit": "Fallback exit",
                "risk_limits": "Risk 2%",
                "confidence": 0.6,
                "uncertainty": "Macro risk",
            },
        )
        assert response.status_code == 200
        payload = response.json()
        assert "Trend following" in payload["rationale_md"]
    app.dependency_overrides.clear()

