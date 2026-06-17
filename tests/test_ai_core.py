"""
Tests for AI module helpers.
"""
from __future__ import annotations

import threading
from types import SimpleNamespace
from unittest.mock import patch


def test_ai_interruption_helper_uses_public_tts_api():
    from jarvis.core import ai

    with patch("jarvis.core.tts.is_interrupted", return_value=True):
        assert ai._is_tts_interrupted() is True


def test_clean_response_strips_basic_markdown():
    from jarvis.core.ai import _clean_response

    cleaned = _clean_response("**Hello**\n- one\n1. two\n# Title")

    assert cleaned == "Hello\none\ntwo\nTitle"


def test_dedupe_function_calls_keeps_only_unique_name_and_args_pairs():
    from jarvis.core.ai import _dedupe_function_calls

    calls = [
        {"name": "open_app", "args": {"app": "chrome"}},
        {"name": "open_app", "args": {"app": "chrome"}},
        {"name": "set_timer", "args": {"duration": "5 seconds"}},
        {"name": "set_timer", "args": {"duration": "10 seconds"}},
    ]

    deduped = _dedupe_function_calls(calls)

    assert deduped == [
        {"name": "open_app", "args": {"app": "chrome"}},
        {"name": "set_timer", "args": {"duration": "5 seconds"}},
        {"name": "set_timer", "args": {"duration": "10 seconds"}},
    ]


def test_normalize_history_for_gemini_drops_broken_tool_turns():
    from jarvis.core.ai import _normalize_history_for_gemini

    history = [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": [{"type": "function_call", "name": "open_app", "args": {"app": "chrome"}}]},
        {"role": "assistant", "content": "extra text that split the tool turn"},
        {"role": "user", "content": [{"type": "function_response", "name": "open_app", "result": "Opening Chrome."}]},
        {"role": "assistant", "content": [{"type": "function_call", "name": "set_timer", "args": {"duration": "20 seconds"}}]},
        {"role": "user", "content": [{"type": "function_response", "name": "set_timer", "result": "Timer set."}]},
        {"role": "assistant", "content": "done"},
    ]

    normalized = _normalize_history_for_gemini(history)

    assert normalized == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "extra text that split the tool turn"},
        {"role": "assistant", "content": "done"},
    ]


def test_normalize_history_for_gemini_drops_leading_tool_pair_without_user_prompt():
    from jarvis.core.ai import _normalize_history_for_gemini

    history = [
        {"role": "assistant", "content": [{"type": "function_call", "name": "set_timer", "args": {"duration": "20 seconds"}}]},
        {"role": "user", "content": [{"type": "function_response", "name": "set_timer", "result": "Timer set."}]},
        {"role": "assistant", "content": "I've set a timer."},
        {"role": "user", "content": "Save that and open it up for me."},
    ]

    normalized = _normalize_history_for_gemini(history)

    assert normalized == [
        {"role": "assistant", "content": "I've set a timer."},
        {"role": "user", "content": "Save that and open it up for me."},
    ]


def test_ask_waits_for_stream_speaker_without_timeout_and_skips_repeat_fallback():
    from jarvis.core import ai

    settings = SimpleNamespace(
        max_history=20,
        model="gemini-test",
        max_tokens=50,
        temperature=0.0,
    )
    spoken: list[str] = []
    join_timeouts: list[float | None] = []
    original_join = threading.Thread.join

    def tracking_join(self, timeout=None):
        if getattr(self, "name", "") == "stream-speaker":
            join_timeouts.append(timeout)
        return original_join(self, timeout)

    def fake_stream(_user_input, _system, _max_history, add_sentence):
        add_sentence("Streamed reply.")
        return "Streamed reply."

    with patch.object(ai, "_active_client", "gemini"):
        with patch.object(ai, "_gemini_client", object()):
            with patch.object(threading.Thread, "join", tracking_join):
                with patch("jarvis.core.ai.get_ai_settings", return_value=settings):
                    with patch("jarvis.core.ai.build_system_prompt", return_value="system"):
                        with patch("jarvis.core.ai._gemini_streaming", side_effect=fake_stream):
                            with patch("jarvis.core.ai._persist_normalized_history"):
                                with patch("jarvis.core.ai._check_and_summarize_history"):
                                    with patch("jarvis.core.ai._is_tts_interrupted", return_value=False):
                                        with patch("jarvis.core.ai.state.add_message"):
                                            with patch("jarvis.core.ai.state.get_history", return_value=[]):
                                                with patch("jarvis.core.tts.speak", side_effect=lambda text: spoken.append(text)):
                                                    result = ai.ask("hello")

    assert result == "Streamed reply."
    assert spoken == ["Streamed reply."]
    assert join_timeouts == [None]
