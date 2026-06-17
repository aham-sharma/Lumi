"""
Unit tests for jarvis.plugins.autoreply module.
"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


class TestAutoreplyScheduleTime:
    """Tests for schedule time parsing."""

    def test_parse_tomorrow_at_time(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("tomorrow at 9am")
        assert result is not None
        assert result.day == (time.localtime().tm_mday + 1) or result.hour == 9

    def test_parse_today_at_time(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("today at 2pm")
        assert result is not None
        assert result.hour == 14

    def test_parse_in_hours(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("in 3 hours")
        assert result is not None

    def test_parse_in_minutes(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("in 30 minutes")
        assert result is not None

    def test_parse_iso_datetime(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("2026-03-28 14:00")
        assert result is not None

    def test_parse_relative_tomorrow(self):
        from jarvis.plugins.autoreply import _parse_schedule_time
        result = _parse_schedule_time("tomorrow")
        assert result is not None
        # Should default to 9am
        assert result.hour == 9


class TestAutoreplyRulesPersistence:
    """Tests for autoreply rules JSON persistence."""

    def test_save_and_load_rules(self, tmp_path):
        from jarvis.plugins.autoreply import _RULES_PATH, _load_rules, _save_rules

        # Override path for test
        import jarvis.plugins.autoreply as ar_module
        original = ar_module._RULES_PATH
        test_path = tmp_path / "test_rules.json"
        ar_module._RULES_PATH = test_path

        try:
            rules = {"test_rule": {"keyword": "hello", "reply_message": "Hi there!", "enabled": True}}
            _save_rules(rules)
            loaded = _load_rules()
            assert loaded == rules
        finally:
            ar_module._RULES_PATH = original

    def test_load_rules_nonexistent(self, tmp_path):
        from jarvis.plugins.autoreply import _load_rules

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._RULES_PATH
        test_path = tmp_path / "nonexistent.json"
        ar_module._RULES_PATH = test_path

        try:
            result = _load_rules()
            assert result == {}
        finally:
            ar_module._RULES_PATH = original


class TestAutoreplyScheduledMessages:
    """Tests for scheduled messages persistence."""

    def test_save_and_load_scheduled(self, tmp_path):
        from jarvis.plugins.autoreply import _MSGS_PATH, _load_scheduled, _save_scheduled

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "test_scheduled.json"
        ar_module._MSGS_PATH = test_path

        try:
            msgs = [
                {"id": "abc123", "phone": "+919876543210", "message": "Hello", "send_at": time.time() + 3600}
            ]
            _save_scheduled(msgs)
            loaded = _load_scheduled()
            assert len(loaded) == 1
            assert loaded[0]["id"] == "abc123"
        finally:
            ar_module._MSGS_PATH = original


class TestAutoreplyPluginTools:
    """Tests for autoreply plugin tool schemas."""

    def test_set_autoreply_schema(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        tools = ap.tools()

        tool = next(t for t in tools if t["name"] == "set_autoreply")
        assert "rule_name" in tool["input_schema"]["properties"]
        assert "keyword" in tool["input_schema"]["properties"]
        assert "reply_message" in tool["input_schema"]["properties"]
        assert tool["input_schema"]["required"] == ["rule_name", "keyword", "reply_message"]

    def test_schedule_whatsapp_schema(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        tools = ap.tools()

        tool = next(t for t in tools if t["name"] == "schedule_whatsapp")
        assert "phone" in tool["input_schema"]["properties"]
        assert "message" in tool["input_schema"]["properties"]
        assert "send_at" in tool["input_schema"]["properties"]
        assert tool["input_schema"]["required"] == ["phone", "message", "send_at"]

    def test_send_broadcast_schema(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        tools = ap.tools()

        tool = next(t for t in tools if t["name"] == "send_broadcast")
        assert "group_name" in tool["input_schema"]["properties"]
        assert "message" in tool["input_schema"]["properties"]
        assert "confirm" in tool["input_schema"]["properties"]

    def test_get_scheduled_messages_schema(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        tools = ap.tools()

        tool = next(t for t in tools if t["name"] == "get_scheduled_messages")
        assert tool["input_schema"]["properties"] == {}


class TestAutoreplySetRule:
    """Tests for set_autoreply functionality."""

    def test_set_rule_saves_to_file(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _RULES_PATH, _save_rules, _load_rules

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._RULES_PATH
        test_path = tmp_path / "test_autoreply_rules.json"
        ar_module._RULES_PATH = test_path

        try:
            ap = AutoreplyPlugin()
            result = ap._set_rule("driving", "driving", "I'm driving, will call later", True)
            assert "driving" in result.lower() or "enabled" in result.lower()

            # Verify persisted
            loaded = _load_rules()
            assert "driving" in loaded
            assert loaded["driving"]["keyword"] == "driving"
        finally:
            ar_module._RULES_PATH = original

    def test_set_rule_empty_keyword_rejected(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        result = ap._set_rule("test", "", "reply", True)
        assert "cannot be empty" in result.lower()

    def test_set_rule_empty_reply_rejected(self):
        from jarvis.plugins.autoreply import AutoreplyPlugin
        ap = AutoreplyPlugin()
        result = ap._set_rule("test", "hello", "", True)
        assert "cannot be empty" in result.lower()


class TestAutoreplyListRules:
    """Tests for list_autoreplies functionality."""

    def test_list_rules_empty(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _RULES_PATH, _save_rules

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._RULES_PATH
        test_path = tmp_path / "empty_rules.json"
        ar_module._RULES_PATH = test_path
        _save_rules({})

        try:
            ap = AutoreplyPlugin()
            result = ap._list_rules()
            assert "no auto-reply" in result.lower() or "no rules" in result.lower()
        finally:
            ar_module._RULES_PATH = original


class TestAutoreplySchedule:
    """Tests for schedule_whatsapp functionality."""

    def test_schedule_invalid_phone_rejected(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "sched_test.json"
        ar_module._MSGS_PATH = test_path

        try:
            ap = AutoreplyPlugin()
            result = ap._schedule("invalid", "Hello", "tomorrow at 9am")
            assert "invalid" in result.lower() or "E.164" in result
        finally:
            ar_module._MSGS_PATH = original

    def test_schedule_past_time_rejected(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "sched_test2.json"
        ar_module._MSGS_PATH = test_path

        try:
            ap = AutoreplyPlugin()
            result = ap._schedule("+919876543210", "Hello", "2020-01-01 00:00")
            assert "past" in result.lower()
        finally:
            ar_module._MSGS_PATH = original

    def test_schedule_unparseable_time_rejected(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "sched_test3.json"
        ar_module._MSGS_PATH = test_path

        try:
            ap = AutoreplyPlugin()
            result = ap._schedule("+919876543210", "Hello", "not a valid time at all xyz")
            assert "could not parse" in result.lower()
        finally:
            ar_module._MSGS_PATH = original


class TestAutoreplyBroadcast:
    """Tests for send_broadcast functionality."""

    def test_broadcast_unknown_group_rejected(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "broadcast_test.json"
        ar_module._MSGS_PATH = test_path

        with patch("jarvis.plugins.autoreply.cfg") as mock_cfg:
            mock_cfg.get.side_effect = lambda *args, **kwargs: kwargs.get("default")

            ap = AutoreplyPlugin()
            result = ap._broadcast("nonexistent_group", "Hello everyone", confirm=False)
            assert "unknown group" in result.lower() or "not found" in result.lower()

    def test_broadcast_requires_confirmation(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "broadcast_test2.json"
        ar_module._MSGS_PATH = test_path

        with patch("jarvis.plugins.autoreply.cfg._data", {"autoreply": {"enabled": True, "groups": {"family": ["+919876543210"]}}}):

            ap = AutoreplyPlugin()
            result = ap._broadcast("family", "Hello", confirm=False)
            # Without confirm=true, should ask for confirmation
            assert "confirm" in result.lower() or "say 'yes'" in result.lower()


class TestAutoreplyCancelScheduled:
    """Tests for cancel_scheduled_message functionality."""

    def test_cancel_unknown_id(self, tmp_path):
        from jarvis.plugins.autoreply import AutoreplyPlugin, _MSGS_PATH

        import jarvis.plugins.autoreply as ar_module
        original = ar_module._MSGS_PATH
        test_path = tmp_path / "cancel_test.json"
        ar_module._MSGS_PATH = test_path

        try:
            ap = AutoreplyPlugin()
            result = ap._cancel_scheduled("nonexistent-id")
            assert "no scheduled" in result.lower() or "not found" in result.lower()
        finally:
            ar_module._MSGS_PATH = original
