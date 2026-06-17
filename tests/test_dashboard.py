"""
Unit tests for jarvis.plugins.dashboard module.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch


class TestDashboardPlugin:
    def test_open_dashboard_uses_actual_bound_port(self):
        from jarvis.plugins import dashboard as dashboard_module
        from jarvis.plugins.dashboard import DashboardPlugin

        plugin = DashboardPlugin()
        dashboard_module._server_port = 8123

        with patch("jarvis.plugins.dashboard.cfg.get", side_effect=lambda *keys, **kwargs: True if keys == ("server", "enabled") else 8000):
            with patch("webbrowser.open") as mock_open:
                result = plugin.run("open_dashboard", {})

        mock_open.assert_called_once_with("http://localhost:8123")
        assert "8123" in result

    def test_build_conversation_export_filters_history(self):
        from jarvis.plugins.dashboard import _build_conversation_export

        with patch("jarvis.plugins.dashboard.state.get_history", return_value=[
            {"role": "user", "content": "hello world"},
            {"role": "assistant", "content": "hi there"},
        ]):
            export = _build_conversation_export("hello")

        assert export["count"] == 1
        assert export["history"][0]["content"] == "hello world"

    def test_build_diagnostics_snapshot_includes_server_state(self):
        from jarvis.plugins import dashboard as dashboard_module

        dashboard_module._server_port = 8123
        dashboard_module.voice_session.mark_awake()
        with patch("jarvis.plugins.dashboard.cfg.validate", return_value=["warn"]):
            with patch("jarvis.plugins.dashboard.cfg.get", side_effect=lambda *keys, **kwargs: 8000 if keys == ("server", "port") else True):
                with patch("jarvis.plugins.dashboard.cfg.get_env", return_value="set"):
                    diag = dashboard_module._build_diagnostics_snapshot()

        assert diag["server"]["active_port"] == 8123
        assert diag["config_warnings"] == ["warn"]
        assert diag["voice_session"]["phase"] == "follow_up"

    def test_build_capabilities_snapshot_uses_registered_tools(self):
        from jarvis.plugins.dashboard import _build_capabilities_snapshot

        snapshot = _build_capabilities_snapshot()

        assert "plugin_count" in snapshot
        assert "tool_count" in snapshot
        assert "plugins" in snapshot

    def test_build_settings_snapshot_reads_editable_fields(self):
        from jarvis.plugins.dashboard import _build_settings_snapshot

        with patch("jarvis.plugins.dashboard.cfg.get", side_effect=lambda *keys, **kwargs: {
            ("ai", "model"): "gemini-2.5-flash",
            ("ai", "max_history"): 30,
            ("user", "name"): "Sir",
            ("user", "default_city"): "Delhi",
            ("stt", "engine"): "whisper",
            ("stt", "listen_timeout"): 4,
            ("stt", "phrase_time_limit"): 8,
            ("wake_word", "enabled"): True,
            ("wake_word", "keyword"): "jarvis",
            ("wake_word", "followup_retries"): 3,
            ("tts", "engine"): "kokoro",
            ("server", "enabled"): False,
            ("server", "host"): "0.0.0.0",
            ("server", "port"): 8000,
            ("notifications", "ntfy_topic"): "jarvis",
            ("autoreply", "enabled"): True,
            ("security", "rate_limit_enabled"): True,
            ("security", "max_requests_per_minute"): 100,
            ("metrics", "enabled"): True,
            ("metrics", "export_interval"): 60,
            ("health_monitor", "enabled"): True,
            ("health_monitor", "cpu_threshold"): 90,
            ("health_monitor", "memory_threshold_mb"): 1024,
            ("health_monitor", "disk_threshold_gb"): 5,
            ("health_monitor", "battery_threshold"): 15,
            ("backup", "enabled"): True,
            ("backup", "interval_hours"): 24,
            ("backup", "keep_count"): 7,
            ("retention", "conversation_history_days"): 30,
            ("retention", "logs_days"): 14,
        }[keys]):
            snapshot = _build_settings_snapshot()

        assert snapshot["ai"]["model"] == "gemini-2.5-flash"
        assert snapshot["user"]["name"] == "Sir"
        assert snapshot["wake_word"]["keyword"] == "jarvis"
        assert snapshot["notifications"]["ntfy_topic"] == "jarvis"
        assert snapshot["server"]["port"] == 8000

    def test_update_settings_persists_subset(self):
        from jarvis.plugins.dashboard import _update_settings

        with patch("jarvis.plugins.dashboard.cfg.set") as mock_set:
            with patch("jarvis.plugins.dashboard.cfg.save"):
                with patch("jarvis.plugins.dashboard._build_settings_snapshot", return_value={"ok": True}):
                    result = _update_settings({
                        "ai": {"max_history": 40},
                        "user": {"name": "Alex"},
                        "wake_word": {"enabled": False},
                        "server": {"port": 8123},
                    })

        assert result == {"ok": True}
        assert mock_set.call_count == 4

    def test_build_approvals_snapshot_reports_count(self):
        from jarvis.plugins.dashboard import _build_approvals_snapshot

        with patch("jarvis.plugins.dashboard.list_approvals", return_value=[{"id": "abc"}]):
            snapshot = _build_approvals_snapshot()

        assert snapshot["count"] == 1
        assert snapshot["items"][0]["id"] == "abc"

    def test_build_activity_snapshot_returns_items(self):
        from jarvis.plugins.dashboard import _build_activity_snapshot

        with patch("jarvis.plugins.dashboard.get_activity", return_value=[{"title": "send_email"}]):
            snapshot = _build_activity_snapshot()

        assert snapshot["count"] == 1
        assert snapshot["items"][0]["title"] == "send_email"

    def test_update_memory_fact_uses_memory_plugin(self):
        from jarvis.plugins.dashboard import _update_memory_fact

        fake_plugin = type("FakePlugin", (), {"update_fact": lambda self, k, v: "ok", "_conn": None})()
        with patch("jarvis.plugins.memory.MemoryPlugin", return_value=fake_plugin):
            result = _update_memory_fact("name", "Alex")

        assert result == "ok"

    def test_build_memory_snapshot_prefers_live_memory_plugin(self):
        from jarvis.core import ai as ai_module
        from jarvis.plugins.dashboard import _build_memory_snapshot

        fake_plugin = type(
            "FakePlugin",
            (),
            {
                "name": "memory",
                "export_snapshot": lambda self: {"current_user": "Alex", "facts": [], "preferences": {}, "contacts": []},
                "search_snapshot": lambda self, query: {"current_user": "Alex", "facts": [{"key": query, "value": "match"}], "preferences": {}, "contacts": []},
            },
        )()

        with patch.dict(ai_module._plugins, {"remember_fact": fake_plugin}, clear=True):
            with patch("jarvis.plugins.memory.MemoryPlugin") as mock_ctor:
                snapshot = _build_memory_snapshot()

        assert snapshot["current_user"] == "Alex"
        mock_ctor.assert_not_called()

    def test_startup_disables_secondary_tts_path(self):
        from jarvis.core import ai as ai_module
        from jarvis.core import stt as stt_module
        from jarvis.plugins import dashboard as dashboard_module
        from jarvis.plugins.dashboard import DashboardPlugin

        plugin = DashboardPlugin()
        dashboard_module._speak_fn = "stale"

        def fake_cfg_get(section, key, default=None):
            values = {
                ("server", "enabled"): True,
                ("server", "host"): "127.0.0.1",
                ("server", "port"): 8000,
            }
            return values.get((section, key), default)

        with patch("jarvis.plugins.dashboard.cfg.get", side_effect=fake_cfg_get):
            with patch.object(ai_module, "ask", return_value="ok"):
                with patch.object(stt_module, "listen", return_value="heard"):
                    with patch("jarvis.plugins.dashboard.threading.Thread", side_effect=lambda *args, **kwargs: MagicMock(start=lambda: None)):
                        plugin.startup()

        assert dashboard_module._speak_fn is None
