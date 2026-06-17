"""
Tests for typed AI settings access.
"""
from __future__ import annotations


def test_get_ai_settings_reads_typed_values():
    from jarvis.core.ai_settings import get_ai_settings

    settings = get_ai_settings()

    assert isinstance(settings.model, str)
    assert isinstance(settings.ollama_model, str)
    assert isinstance(settings.max_tokens, int)
    assert isinstance(settings.max_history, int)
    assert isinstance(settings.temperature, float)
