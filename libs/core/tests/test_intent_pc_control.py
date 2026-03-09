from libs.core.intent import match_intent


def test_match_intent_pc_control_url_explicit():
    intent = match_intent("Bitte oeffne https://example.com im Browser")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "open_url"
    assert intent.payload["params"]["url"] == "https://example.com"
    assert intent.implicit_pattern is None


def test_match_intent_pc_control_url_implicit():
    intent = match_intent("I should check example.com in the browser later")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "open_url"
    assert intent.implicit_pattern == "implicit_pc_control"


def test_match_intent_pc_control_launch_app_explicit():
    intent = match_intent("Open Spotify")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "launch_app"
    assert intent.payload["params"]["command"] == "spotify.exe"
    assert intent.implicit_pattern is None


def test_match_intent_pc_control_launch_app_implicit():
    intent = match_intent("I should have VS Code ready")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "launch_app"
    assert intent.payload["params"]["command"] == "Code.exe"
    assert intent.implicit_pattern == "implicit_pc_control"


def test_match_intent_pc_control_launch_app_conversational():
    intent = match_intent("Waere cool wenn du Spotify aufmachen kannst")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "launch_app"
    assert intent.payload["params"]["command"] == "spotify.exe"


def test_match_intent_pc_control_launch_app_implicit_soft_phrase():
    intent = match_intent("Wenn du kurz Zeit hast, waere Spotify jetzt praktisch")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "launch_app"
    assert intent.payload["params"]["command"] == "spotify.exe"
    assert intent.implicit_pattern == "implicit_pc_control"


def test_match_intent_pc_control_url_implicit_later_phrase():
    intent = match_intent("When you get a chance later, could you check docs.python.org?")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "open_url"
    assert intent.implicit_pattern == "implicit_pc_control"


def test_match_intent_pc_control_close_app():
    intent = match_intent("Close Spotify now")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "terminate_process"
    assert intent.payload["params"]["name"] == "spotify.exe"
    assert intent.implicit_pattern is None


def test_match_intent_pc_control_switch_window():
    intent = match_intent("switch window")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "hotkey"
    assert intent.payload["params"]["keys"] == ["alt", "tab"]


def test_match_intent_pc_control_search_web():
    intent = match_intent("Search quarterly OKR template")
    assert intent is not None
    assert intent.intent == "pc_control_action"
    assert intent.payload["action"] == "open_url"
    assert "google.com/search" in intent.payload["params"]["url"]
    assert "quarterly+okr+template" in intent.payload["params"]["url"]
