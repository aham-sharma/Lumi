"""
jarvis/plugins/browser.py — Browser control and web search.
"""
from __future__ import annotations

import subprocess
import urllib.parse
import webbrowser
from typing import Any

from ..core.activity import log_activity
from ..core.plugin import Plugin

SITES = {
    "youtube":   "https://youtube.com",
    "google":    "https://google.com",
    "gmail":     "https://mail.google.com",
    "github":    "https://github.com",
    "reddit":    "https://reddit.com",
    "twitter":   "https://twitter.com",
    "x":         "https://twitter.com",
    "netflix":   "https://netflix.com",
    "spotify":   "https://open.spotify.com",
    "whatsapp":  "https://web.whatsapp.com",
    "linkedin":  "https://linkedin.com",
    "amazon":    "https://amazon.in",
    "wikipedia":  "https://wikipedia.org",
    "chatgpt":   "https://chat.openai.com",
    "notion":    "https://notion.so",
}

BROWSERS = ["chrome.exe", "firefox.exe", "msedge.exe", "opera.exe", "brave.exe"]


class BrowserPlugin(Plugin):
    name = "browser"

    def tools(self) -> list[dict]:
        site_list = ", ".join(SITES.keys())
        return [
            {
                "name": "open_website",
                "description": f"Open a website in the browser. Known sites: {site_list}. Also accepts full URLs.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "site": {"type": "string", "description": "Site name or full URL"},
                    },
                    "required": ["site"],
                },
            },
            {
                "name": "google_search",
                "description": (
                    "Search Google directly for a query by opening the Google results page. "
                    "Use this for requests like 'search X on Google' instead of opening google.com and typing."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search query to run on Google"},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "close_browser",
                "description": "Close all browser windows.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "open_website":
                return self._open(args["site"])
            case "google_search":
                return self._google_search(args["query"])
            case "close_browser":
                return self._close_all()
        return "Unknown browser command."

    def _open(self, site: str) -> str:
        url = SITES.get(site.lower())
        if not url:
            # Accept raw URLs
            if site.startswith("http"):
                url = site
            else:
                url = f"https://{site}"
        webbrowser.open(url)
        log_activity("action", "completed", "open_website", f"Opened {url}.", {"site": site, "url": url})
        return f"Opening {site}."

    def _google_search(self, query: str) -> str:
        url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
        webbrowser.open(url)
        log_activity("action", "completed", "google_search", f"Searched Google for {query}.", {"query": query, "url": url})
        return f"Searching Google for {query}."

    def _close_all(self) -> str:
        killed = []
        for proc in BROWSERS:
            try:
                r = subprocess.run(["taskkill", "/F", "/IM", proc], capture_output=True)
                if r.returncode == 0:
                    killed.append(proc.replace(".exe", ""))
            except Exception:
                pass
        log_activity("action", "completed", "close_browser", f"Closed browsers: {', '.join(killed) if killed else 'none'}.", {"killed": killed})
        return f"Closed: {', '.join(killed)}." if killed else "No browser found running."
