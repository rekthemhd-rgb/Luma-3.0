import asyncio
import time

import pytest

from apps.voice.app import conversation
from apps.voice.app import main as voice_main


def test_state_machine_transitions():
    state = conversation.VoiceState.IDLE
    state = conversation.apply_transition(state, conversation.VoiceEvent.WAKE)
    assert state == conversation.VoiceState.WAKE_ARMED
    state = conversation.apply_transition(state, conversation.VoiceEvent.AUDIO_START)
    assert state == conversation.VoiceState.LISTENING_USER
    state = conversation.apply_transition(state, conversation.VoiceEvent.UTTERANCE_END)
    assert state == conversation.VoiceState.THINKING
    state = conversation.apply_transition(state, conversation.VoiceEvent.RESPONSE_READY)
    assert state == conversation.VoiceState.SPEAKING
    state = conversation.apply_transition(state, conversation.VoiceEvent.TTS_DONE)
    assert state == conversation.VoiceState.WAITING_USER
    state = conversation.apply_transition(state, conversation.VoiceEvent.TIMEOUT)
    assert state == conversation.VoiceState.ENDING
    state = conversation.apply_transition(state, conversation.VoiceEvent.END)
    assert state == conversation.VoiceState.IDLE


def test_adaptive_silence_threshold():
    cfg = conversation.ConversationConfig()
    tracker = conversation.AdaptiveSilenceTracker()
    for _ in range(50):
        tracker.update(is_speech=False, frame_ms=20, energy=50.0)
    slow = tracker.dynamic_silence_ms(cfg)
    assert slow >= cfg.base_silence_ms
    tracker = conversation.AdaptiveSilenceTracker()
    for _ in range(80):
        tracker.update(is_speech=True, frame_ms=20, energy=800.0)
    fast = tracker.dynamic_silence_ms(cfg)
    assert fast <= cfg.base_silence_ms


def test_stop_phrases_detection():
    for phrase in [
        "stop",
        "stopp",
        "danke",
        "das war's",
        "passt",
        "genug",
        "thanks",
        "that's all",
        "cancel",
        "goodbye",
    ]:
        assert conversation.is_stop_phrase(phrase)


def test_language_matching():
    assert conversation.detect_language("Guten Morgen") == "de"
    assert conversation.detect_language("Hello there") == "en"


def test_timeout_behavior_wait_window():
    cfg = conversation.ConversationConfig()
    short = conversation.estimate_wait_timeout_ms("Okay.", cfg)
    long = conversation.estimate_wait_timeout_ms("This is a longer answer with several words.", cfg)
    assert cfg.keep_alive_min_ms <= short <= cfg.keep_alive_max_ms
    assert cfg.keep_alive_min_ms <= long <= cfg.keep_alive_max_ms
    assert long >= short


def test_ws_schema_validation():
    assert conversation.validate_ws_payload({"v": 1, "type": "STATE_UPDATE", "ts": "now"}, direction="server")
    assert not conversation.validate_ws_payload({"type": "STATE_UPDATE", "ts": "now"}, direction="server")
    assert conversation.validate_ws_payload(
        {"v": 1, "type": "AUDIO_FRAME", "data_base64": "abc"}, direction="client"
    )
    assert not conversation.validate_ws_payload({"v": 1, "type": "AUDIO_FRAME"}, direction="client")


def test_extract_response_text_includes_mission_prefix():
    payload = {
        "report_md": "# Summary\nAction pending approval\n\n# Actions\n- approve",
        "goal_payload": {"mission": {"status": "awaiting_approval"}},
    }
    text = voice_main._extract_response_text(payload)
    assert text.startswith("Ich warte auf deine Freigabe.")


def test_update_mission_followup_window_for_open_status():
    session = voice_main.VoiceSession()
    response = {"goal_payload": {"mission": {"status": "needs_input"}}}
    voice_main._update_mission_followup_window(session, response)
    assert session.mission_status == "needs_input"
    assert session.mission_followup_deadline_ts is not None


def test_can_auto_resume_without_wake_when_idle_open_mission():
    session = voice_main.VoiceSession()
    session.state = conversation.VoiceState.IDLE
    session.mission_status = "awaiting_approval"
    session.mission_followup_deadline_ts = time.time() + 30.0
    assert voice_main._can_auto_resume_without_wake(session, "Mach weiter mit dem Entwurf")


def test_cannot_auto_resume_when_deadline_expired():
    session = voice_main.VoiceSession()
    session.state = conversation.VoiceState.IDLE
    session.mission_status = "needs_input"
    session.mission_followup_deadline_ts = 0.0
    assert not voice_main._can_auto_resume_without_wake(session, "Mach weiter")


def test_register_barge_in_audio_triggers_request():
    session = voice_main.VoiceSession()
    loud_chunk = (1000).to_bytes(2, "little", signed=True) * 160
    for _ in range(15):
        voice_main._register_barge_in_audio(session, loud_chunk, frame_ms=20)
    assert session.barge_in_requested is True
    assert len(session.barge_in_buffer) > 0


def test_register_barge_in_audio_ignores_low_energy():
    session = voice_main.VoiceSession()
    quiet_chunk = (5).to_bytes(2, "little", signed=True) * 160
    for _ in range(20):
        voice_main._register_barge_in_audio(session, quiet_chunk, frame_ms=20)
    assert session.barge_in_requested is False
    assert len(session.barge_in_buffer) == 0


def test_is_echo_transcript_jaccard_similarity():
    text = "turn on desk lamp now"
    assistant = "please turn on the desk lamp now"
    assert voice_main._is_echo_transcript(text, assistant)


@pytest.mark.asyncio
async def test_barge_in_finishes_sentence():
    session = voice_main.VoiceSession()
    session.barge_in_requested = True
    provider = voice_main.LocalSilenceTTS(sample_rate_hz=8000, channels=1)

    class DummyWS:
        def __init__(self):
            self.frames = 0

        async def send_json(self, _payload):
            self.frames += 1

    ws = DummyWS()
    text = "First sentence. Second sentence."
    barge_in = await voice_main._stream_tts_audio(ws, text, provider, session)
    assert barge_in is True
