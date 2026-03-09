import base64

from fastapi.testclient import TestClient

import apps.voice.app.main as voice_main


def test_voice_ws_streams_audio_frames(monkeypatch):
    async def fake_auth_headers(_client):
        return {}

    async def fake_create_session(_client, _headers):
        return 123

    async def fake_run_command(_client, _headers, _session_id, _text, _language):
        return {"text": "Hello there"}

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(voice_main, "_get_auth_headers", fake_auth_headers)
    monkeypatch.setattr(voice_main, "_create_voice_session", fake_create_session)
    monkeypatch.setattr(voice_main, "_run_assistant_command", fake_run_command)
    monkeypatch.setattr(voice_main, "_send_wake_event", noop)
    monkeypatch.setattr(voice_main, "_send_cancel_event", noop)
    async def fake_run_stt(*_args, **_kwargs):
        return "hello"

    monkeypatch.setattr(voice_main, "_run_stt", fake_run_stt)

    client = TestClient(voice_main.app)
    with client.websocket_connect("/ws/voice") as ws:
        ws.receive_json()
        ws.send_json({"v": 1, "type": "WAKE", "text": "Jarvis", "device_token": "devtoken"})
        ws.receive_json()
        ws.send_json({"v": 1, "type": "COMMAND", "text": "Hello there"})
        frames = []
        audio_policies = []
        final_seen = False
        for _ in range(120):
            payload = ws.receive_json()
            if payload.get("type") == "AUDIO_POLICY":
                audio_policies.append(payload.get("policy"))
            if payload.get("type") == "TTS_AUDIO_FRAME":
                frames.append(payload)
                if payload.get("is_final"):
                    final_seen = True
                    break
        assert frames
        assert final_seen
        assert "duck" in audio_policies
        decoded = base64.b64decode(frames[0]["data_base64"] or "")
        assert isinstance(decoded, bytes)

