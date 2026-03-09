from libs.core.intent import match_intent


def test_match_intent_implicit_task_from_plain_obligation_sentence():
    intent = match_intent("Ich muss noch den Quartalsreport schreiben.")
    assert intent is not None
    assert intent.intent == "create_followup"
    assert intent.implicit_pattern == "implicit_task"
    assert intent.payload["task_like"] is True
    assert "Quartalsreport" in intent.payload["suggested_action"]


def test_match_intent_implicit_task_with_queue_sequence():
    intent = match_intent("Ich hab noch Budgetplanung vorbereiten, dann Team-Update schreiben.")
    assert intent is not None
    assert intent.intent == "create_followup"
    assert intent.implicit_pattern == "implicit_task"
    queue = intent.payload.get("task_queue") or []
    assert queue
    assert any("Team-Update" in str(item) for item in queue)


def test_match_intent_implicit_task_does_not_override_email_reply():
    intent = match_intent("Ich muss noch auf die Mail an Nina antworten.")
    assert intent is not None
    assert intent.intent == "prepare_email_reply"
    assert intent.implicit_pattern == "implicit_email_reply"
