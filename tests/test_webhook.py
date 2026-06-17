"""
Tests for webhook safety controls.
"""
from __future__ import annotations


class TestWebhookPlugin:
    def test_generic_webhook_requires_confirmation(self):
        from jarvis.plugins.webhook import WebhookPlugin

        plugin = WebhookPlugin()
        result = plugin._send_webhook("https://example.com/hook", {"a": 1}, "POST", confirm=False)
        assert "confirm=true" in result.lower()

    def test_blocks_local_webhook_urls(self):
        from jarvis.plugins.webhook import WebhookPlugin

        plugin = WebhookPlugin()
        result = plugin._send_webhook("https://localhost/hook", {}, "POST", confirm=True)
        assert "not allowed" in result.lower()
