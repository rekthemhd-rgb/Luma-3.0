from libs.core import email_triage


def test_heuristic_marks_transactional_as_important():
    decision = email_triage._heuristic_classify(
        subject="Rechnung 2024-01",
        snippet="Bitte bezahlen Sie die Rechnung bis zum 10.03.",
        sender="billing@example.com",
        headers={},
        label_ids=set(),
        sender_replied_before=False,
    )
    assert decision.category == "important"
    assert decision.action == "keep"


def test_heuristic_marks_newsletter_delete_when_unsubscribe():
    decision = email_triage._heuristic_classify(
        subject="Newsletter Februar",
        snippet="Jetzt 30% Rabatt",
        sender="news@example.com",
        headers={"list-unsubscribe": "<mailto:unsubscribe@example.com>"},
        label_ids=set(),
        sender_replied_before=False,
    )
    assert decision.category in {"newsletter", "low"}
    assert decision.action in {"delete", "archive"}


def test_heuristic_sender_replied_before_is_important():
    decision = email_triage._heuristic_classify(
        subject="Project update",
        snippet="Can you review the latest draft?",
        sender="person@example.com",
        headers={},
        label_ids=set(),
        sender_replied_before=True,
    )
    assert decision.category == "important"
    assert decision.importance >= 80
