"""
Unit tests for jarvis.plugins.email module.
"""
from __future__ import annotations

from unittest.mock import patch


def test_send_returns_setup_message_when_gmail_needs_authorization(monkeypatch):
    from jarvis.plugins.email import EmailPlugin

    monkeypatch.delenv("SMTP_EMAIL", raising=False)
    monkeypatch.delenv("SMTP_PASSWORD", raising=False)

    plugin = EmailPlugin()

    with patch("jarvis.plugins.email._get_service", return_value=None):
        with patch("jarvis.plugins.email.log_activity"):
            with patch("jarvis.plugins.email._gmail_setup_message", return_value="auth needed"):
                result = plugin._send(
                    "user@example.com",
                    "Hi",
                    "Hi",
                    None,
                    None,
                    True,
                )

    assert result == "auth needed"


def test_read_returns_setup_message_when_gmail_is_unavailable():
    from jarvis.plugins.email import EmailPlugin

    plugin = EmailPlugin()

    with patch("jarvis.plugins.email._get_service", return_value=None):
        with patch("jarvis.plugins.email._gmail_setup_message", return_value="not configured"):
            result = plugin._read(5, True, "")

    assert result == "not configured"
