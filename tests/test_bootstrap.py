"""
Tests for startup/bootstrap hardening.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


class TestConfigValidation:
    def test_get_env_supports_legacy_alias(self, monkeypatch):
        from jarvis.core.config import _Config

        monkeypatch.delenv("OPENWEATHER_API_KEY", raising=False)
        monkeypatch.setenv("OPENWEATHERMAP_API_KEY", "legacy-key")

        cfg = _Config()
        assert cfg.get_env("OPENWEATHER_API_KEY") == "legacy-key"

    def test_validate_reports_bad_config(self):
        from jarvis.core.config import _Config

        cfg = _Config()
        cfg._data["plugins"]["enabled"] = "weather"
        cfg._data["server"]["port"] = 70000
        cfg._data["tts"]["engine"] = "broken"

        issues = cfg.validate()
        assert any("plugins.enabled" in issue for issue in issues)
        assert any("server.port" in issue for issue in issues)
        assert any("tts.engine" in issue for issue in issues)


class TestBootstrap:
    def test_load_plugins_skips_unknown_and_failures(self):
        from jarvis.core import bootstrap

        class GoodPlugin:
            name = "memory"

            def startup(self):
                return None

            def tools(self):
                return []

            def run(self, tool_name, args):
                return ""

        class BadPlugin:
            def __init__(self):
                raise RuntimeError("boom")

        loaded = []

        def register(plugin):
            loaded.append(plugin.name)

        with patch.dict(
            bootstrap.PLUGIN_SPECS,
            {
                "good": ("fake.good", "GoodPlugin"),
                "bad": ("fake.bad", "BadPlugin"),
            },
            clear=True,
        ):
            with patch("jarvis.core.bootstrap.get_plugin_class", side_effect=[GoodPlugin, BadPlugin]):
                instances, memory_plugin, statuses = bootstrap.load_plugins(
                    ["good", "bad", "missing"],
                    register_plugin=register,
                )

        assert len(instances) == 1
        assert memory_plugin is instances[0]
        assert loaded == ["memory"]
        assert [(s.name, s.ok) for s in statuses] == [
            ("good", True),
            ("bad", False),
            ("missing", False),
        ]


class TestStartupSmoke:
    def test_import_main_smoke(self, tmp_path):
        repo_root = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        env["JARVIS_LOG"] = str(tmp_path / "jarvis.log")

        result = subprocess.run(
            [sys.executable, "-c", "import jarvis.main; print('import ok')"],
            cwd=repo_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

        assert result.returncode == 0, result.stderr or result.stdout
        assert "import ok" in result.stdout
