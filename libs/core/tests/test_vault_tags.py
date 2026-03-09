from libs.core import knowledge_vault


def test_extract_tags_basic():
    tags = knowledge_vault._extract_tags("Invoice payment for March utilities and rent")
    assert "invoice" in tags


def test_fallback_summary():
    summary = knowledge_vault._fallback_summary("Sentence one. Sentence two. Sentence three.")
    assert summary.startswith("Sentence one")
