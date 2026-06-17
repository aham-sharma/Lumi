"""
Tests for jarvis.plugins.browser module.
"""
from __future__ import annotations

from unittest.mock import patch


def test_google_search_opens_google_results_url():
    from jarvis.plugins.browser import BrowserPlugin

    plugin = BrowserPlugin()

    with patch("jarvis.plugins.browser.webbrowser.open") as mock_open:
        result = plugin.run("google_search", {"query": "jarvis voice assistant"})

    assert result == "Searching Google for jarvis voice assistant."
    mock_open.assert_called_once_with("https://www.google.com/search?q=jarvis%20voice%20assistant")
