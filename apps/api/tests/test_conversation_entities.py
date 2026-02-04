from libs.core.conversation_entities import extract_entities


def test_extract_entities_from_summary():
    text = (
        "Decision: We will ship the alpha build.\\n"
        "Action item: Send draft to Alex.\\n"
        "See roadmap.pdf for details.\\n"
        "#Apollo project update."
    )
    entities = extract_entities(text)
    entity_types = {entity["type"] for entity in entities}
    assert {"Decision", "Task", "DocumentReference", "ProjectTag", "Person"} <= entity_types
    assert any(entity["name"] == "roadmap.pdf" for entity in entities)
