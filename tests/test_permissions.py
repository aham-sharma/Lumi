"""
Tests for centralized permission policies.
"""
from __future__ import annotations

from unittest.mock import patch


def test_requires_confirmation_uses_config_override():
    from jarvis.core.permissions import requires_confirmation

    with patch("jarvis.core.permissions.cfg.get", return_value={"require_confirmation": False}):
        assert requires_confirmation("send_email") is False


def test_enforce_confirmation_blocks_when_required():
    from jarvis.core.permissions import enforce_confirmation

    with patch("jarvis.core.permissions.requires_confirmation", return_value=True):
        allowed, message = enforce_confirmation("send_email", False, preview="send an email")

    assert allowed is False
    assert "confirm=true" in message


def test_update_policies_persists_known_actions():
    from jarvis.core.permissions import update_policies

    with patch("jarvis.core.permissions.cfg.set") as mock_set:
        with patch("jarvis.core.permissions.cfg.save"):
            with patch("jarvis.core.permissions.get_policy_snapshot", return_value={"count": 1}):
                result = update_policies({"send_email": False, "unknown": True})

    assert result == {"count": 1}
    mock_set.assert_called_once()
