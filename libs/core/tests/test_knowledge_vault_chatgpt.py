from libs.core import knowledge_vault


def test_extract_chatgpt_export_text_from_mapping():
    payload = {
        "title": "Trip planning",
        "mapping": {
            "node-1": {
                "message": {
                    "author": {"role": "user"},
                    "create_time": 1700000000,
                    "content": {"parts": ["Plan me a weekend in Berlin"]},
                }
            },
            "node-2": {
                "message": {
                    "author": {"role": "assistant"},
                    "create_time": 1700000001,
                    "content": {"parts": ["Sure. Day 1: museums. Day 2: lake."]},
                }
            },
        },
    }
    text = knowledge_vault._extract_chatgpt_export_text(payload)
    assert text is not None
    assert "Conversation: Trip planning" in text
    assert "user@2023-11-14T22:13:20: Plan me a weekend in Berlin" in text
    assert "assistant@2023-11-14T22:13:21: Sure. Day 1: museums. Day 2: lake." in text


def test_extract_chatgpt_export_text_from_message_list():
    payload = [
        {"role": "user", "content": {"parts": ["Summarize my notes"]}},
        {"role": "assistant", "content": {"parts": ["You have 3 key tasks."]}},
    ]
    text = knowledge_vault._extract_chatgpt_export_text(payload)
    assert text is not None
    assert "Conversation: ChatGPT Conversation" in text
    assert "user: Summarize my notes" in text
    assert "assistant: You have 3 key tasks." in text
