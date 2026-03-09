import os

TEST_DB_PATH = os.path.abspath("./test_alexa.db")
if os.path.exists(TEST_DB_PATH):
    os.remove(TEST_DB_PATH)

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test_alexa.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

import httpx
from fastapi.testclient import TestClient

from app.main import app
from app.routers import alexa as alexa_router
from libs.core.alexa_tools import AlexaCommandResult, AlexaProxyClient


class FakeAlexaClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def execute(self, command: str, parameters: dict) -> AlexaCommandResult:
        self.calls.append((command, parameters))
        return AlexaCommandResult(status="ok", request_id="req-123", payload={"received": command})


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


def test_alexa_skill_executes_command():
    fake = FakeAlexaClient()
    app.dependency_overrides[alexa_router._get_alexa_client_dep] = lambda: fake
    with TestClient(app) as client:
        headers = _auth_headers(client, "alexa@example.com")
        response = client.post(
            "/alexa/skill",
            headers=headers,
            json={"command": "scene.movie_night", "parameters": {"room": "living_room"}},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["status"] == "ok"
        assert fake.calls == [("scene.movie_night", {"room": "living_room"})]
    app.dependency_overrides.clear()


def test_alexa_proxy_client_posts_command():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"status": "ok", "request_id": "abc"})

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport, base_url="https://proxy.example.com")
    tool = AlexaProxyClient("https://proxy.example.com", token="secret", http_client=client)
    result = tool.execute("lights.set", {"level": 30})
    assert result.status == "ok"
    assert result.request_id == "abc"
    assert captured["url"] == "https://proxy.example.com/execute"
    assert captured["auth"] == "Bearer secret"
    client.close()

