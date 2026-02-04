import os

os.environ.setdefault("DATABASE_URL", "sqlite+pysqlite:///./test.db")
os.environ.setdefault("ATLAS_DISABLE_CELERY", "true")

from libs.core.guardrails import analyze_message


def test_guardrails_flags_aggressive_language():
    result = analyze_message("This is unacceptable and terrible!!!")
    assert result.reasons
    assert result.risk_level in {"medium", "high"}
    assert result.suggestion
    assert result.voice_prompt


def test_guardrails_flags_emotional_language():
    result = analyze_message("I'm frustrated and disappointed about the delay.")
    assert result.reasons
    assert result.risk_level in {"medium", "high"}
    assert result.suggestion
    assert result.voice_prompt


def test_guardrails_flags_manipulative_language():
    result = analyze_message("If you cared, you'd do this now.")
    assert "Potentially manipulative language detected." in result.reasons
    assert result.risk_level == "high"
