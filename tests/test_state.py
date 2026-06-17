"""
Unit tests for jarvis.core.state module.
"""
from pathlib import Path
import threading
import time

import pytest

from jarvis.core.state import JarvisState, state


class TestJarvisState:
    """Tests for JarvisState singleton."""

    def test_singleton(self):
        """Test that state is a singleton."""
        from jarvis.core import state as state_module
        assert state_module.state is state

    def test_conversation_history(self):
        """Test conversation history management."""
        state.clear_history()
        state.add_message("user", "hello")
        state.add_message("assistant", "hi there")

        history = state.get_history()
        assert len(history) == 2
        assert history[0]["role"] == "user"
        assert history[0]["content"] == "hello"

    def test_conversation_history_truncation(self):
        """Test that history is truncated to max_history."""
        state.clear_history()
        state.add_message("user", "msg", max_history=5)

        for i in range(10):
            state.add_message("user", f"msg{i}", max_history=5)

        history = state.get_history()
        assert len(history) <= 5

    def test_caps(self):
        """Test capability flags."""
        state.set_cap("test_cap", True)
        assert state.has("test_cap") is True
        assert state.has("nonexistent") is False

    def test_timers(self):
        """Test timer registry."""
        state.cancel_timer("nonexistent")  # Should not raise

        timer = threading.Timer(60, lambda: None)
        state.add_timer("my_timer", timer)
        assert "my_timer" in state.list_timers()

        state.cancel_timer("my_timer")
        assert "my_timer" not in state.list_timers()

    def test_cache(self):
        """Test TTL cache."""
        state.cache_set("test_key", "test_value", ttl=1)
        assert state.cache_get("test_key") == "test_value"

        # Wait for expiry
        time.sleep(1.1)
        assert state.cache_get("test_key") is None

    def test_song(self):
        """Test song state."""
        state.set_song("Test Song - Artist")
        assert state.get_song() == "Test Song - Artist"

        state.clear_song()
        assert state.get_song() == ""

    def test_runtime_snapshot_persists_history_song_and_summary(self, tmp_path):
        runtime_path = tmp_path / "runtime.json"

        local_state = JarvisState()
        local_state._state_path = runtime_path
        local_state.clear_history()
        local_state.add_message("user", "hello")
        local_state.set_song("Test Song")
        local_state.set_memory_summary("short summary")

        reloaded = JarvisState()
        reloaded._state_path = runtime_path
        reloaded.conversation_history = []
        reloaded.current_song_title = ""
        reloaded.memory_summary = ""
        reloaded._load_runtime()

        assert reloaded.get_history()[-1]["content"] == "hello"
        assert reloaded.get_song() == "Test Song"
        assert reloaded.memory_summary == "short summary"


class TestThreadSafety:
    """Tests for thread safety."""

    def test_concurrent_history_writes(self):
        """Test concurrent writes to conversation history."""
        state.clear_history()

        def add_messages(count):
            for i in range(count):
                state.add_message("user", f"msg{i}", max_history=100)

        threads = [threading.Thread(target=add_messages, args=(10,)) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # All messages should be recorded (up to max_history=100)
        history = state.get_history()
        assert len(history) >= 50  # At least 50 messages

    def test_concurrent_cache_access(self):
        """Test concurrent cache access."""
        def set_and_get():
            for i in range(100):
                state.cache_set("key", i, ttl=60)
                state.cache_get("key")

        threads = [threading.Thread(target=set_and_get) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
