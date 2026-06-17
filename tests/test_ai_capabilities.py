"""
Tests for AI capability description helpers.
"""
from __future__ import annotations


def test_describe_registered_tools_groups_by_plugin(monkeypatch):
    from jarvis.core import ai

    monkeypatch.setattr(
        ai,
        "_raw_tools",
        [
            {"name": "tool_b", "description": "B"},
            {"name": "tool_a", "description": "A"},
        ],
    )
    plugin = type("Plugin", (), {"name": "memory"})()
    monkeypatch.setattr(ai, "_plugins", {"tool_a": plugin, "tool_b": plugin})

    summary = ai.describe_registered_tools()

    assert summary["plugin_count"] == 1
    assert summary["tool_count"] == 2
    assert summary["plugins"][0]["name"] == "memory"
    assert [tool["name"] for tool in summary["plugins"][0]["tools"]] == ["tool_a", "tool_b"]
