"""
Tests for AI prompt assembly.
"""
from __future__ import annotations

from unittest.mock import patch


def test_build_system_prompt_includes_memory_context():
    from jarvis.core.ai_prompt import build_system_prompt

    class MemoryPlugin:
        def get_context_for_prompt(self):
            return "\nKnown preference: dark mode"

    with patch("jarvis.core.ai_prompt.state.get_history", return_value=[]):
        prompt = build_system_prompt({"memory": MemoryPlugin()})

    assert "Known preference: dark mode" in prompt
    assert "{memory_context}" not in prompt


def test_build_system_prompt_includes_google_search_and_weather_guardrails():
    from jarvis.core.ai_prompt import build_system_prompt

    with patch("jarvis.core.ai_prompt.state.get_history", return_value=[]):
        prompt = build_system_prompt({})

    assert "call google_search NOW instead of open_website or type_text" in prompt
    assert "Only call get_weather if the user explicitly mentions weather" in prompt
    assert "Never infer weather intent from unrelated phrases." in prompt
