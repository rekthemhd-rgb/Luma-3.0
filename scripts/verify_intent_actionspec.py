import os
from unittest.mock import patch

from fastapi.testclient import TestClient

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./verify_intent_actionspec.db")
os.environ.setdefault("JARVIS_DISABLE_CELERY", "true")

from app.main import app


def _auth_headers(client: TestClient, email: str) -> dict:
    client.post("/auth/register", json={"email": email, "password": "secret", "role": "OWNER"})
    login = client.post("/auth/login", data={"username": email, "password": "secret"})
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    structured = (
        '{"intent":"world_search","confidence":0.94,"domain":"world","action":"query",'
        '"args":{"query":"budget meeting"},"requires_followup":false}'
    )
    with patch("app.routers.assistant_command.local_llm.generate_response", return_value=structured):
        with TestClient(app) as client:
            headers = _auth_headers(client, "verify-actionspec@example.com")
            response = client.post("/assistant-command", headers=headers, json={"text": "Finde Budget Meeting Infos"})
            body = response.json()
            print("assistant_command:", "Finde Budget Meeting Infos")
            print("action_spec:", body.get("goal_payload", {}).get("action_spec"))
            print("execution_result:", body.get("goal_payload", {}).get("execution"))


if __name__ == "__main__":
    main()
