"""
jarvis/plugins/browser_auto.py - Reliable browser automation via Playwright.

Much more reliable than mouse-clicking a browser window for web tasks.
Use this for: filling forms, scraping JS-rendered pages, logging in, clicking buttons.

Install: pip install playwright
         playwright install chromium
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.browser_auto")

_browser_lock = threading.Lock()
_playwright_instance = None
_browser_instance = None
_page_instance = None


class BrowserAutoPlugin(Plugin):
    name = "browser_auto"

    def startup(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: F401
            logger.info("Browser automation ready (playwright).")
        except ImportError:
            logger.warning(
                "playwright not installed. Run: pip install playwright && playwright install chromium"
            )

    def shutdown(self) -> None:
        self._close_browser()

    def tools(self) -> list[dict]:
        return [
            {
                "name": "browser_navigate",
                "description": (
                    "Open a URL in an automated browser and wait for it to load. "
                    "Use for JS-rendered sites, login pages, or any form you need to fill. "
                    "More reliable than opening a browser window and clicking manually."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Full URL to navigate to"},
                        "headless": {
                            "type": "boolean",
                            "description": "Run browser in background (true) or visible (false, default)",
                            "default": False,
                        },
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "browser_get_text",
                "description": (
                    "Get the full visible text content of the current browser page. "
                    "Use after browser_navigate to read the page content."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "browser_click_element",
                "description": (
                    "Click a button, link, or any element on the current browser page by its text label or CSS selector. "
                    "Examples: 'Submit', 'Sign in', '#login-btn', '.btn-primary'"
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "target": {
                            "type": "string",
                            "description": "Button text, link text, or CSS selector to click",
                        },
                    },
                    "required": ["target"],
                },
            },
            {
                "name": "browser_type_into",
                "description": (
                    "Type text into an input field on the current browser page. "
                    "Specify the field by placeholder text, label, or CSS selector."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "selector": {
                            "type": "string",
                            "description": "Placeholder text, field label, or CSS selector of the input",
                        },
                        "text": {"type": "string", "description": "Text to type"},
                    },
                    "required": ["selector", "text"],
                },
            },
            {
                "name": "browser_screenshot",
                "description": "Take a screenshot of the current browser page and save it to a file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "File path to save screenshot (default: Desktop/browser_shot.png)",
                        },
                    },
                },
            },
            {
                "name": "browser_close",
                "description": "Close the automated browser session.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "browser_navigate":
                return self._navigate(args["url"], bool(args.get("headless", False)))
            case "browser_get_text":
                return self._get_text()
            case "browser_click_element":
                return self._click(args["target"])
            case "browser_type_into":
                return self._type_into(args["selector"], args["text"])
            case "browser_screenshot":
                import os
                default = os.path.join(os.path.expanduser("~"), "Desktop", "browser_shot.png")
                return self._screenshot(args.get("path", default))
            case "browser_close":
                return self._close_browser()
            case _:
                return f"Unknown browser_auto tool: {tool_name}"

    def _get_page(self):
        global _playwright_instance, _browser_instance, _page_instance
        return _playwright_instance, _browser_instance, _page_instance

    def _navigate(self, url: str, headless: bool) -> str:
        global _playwright_instance, _browser_instance, _page_instance
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return "playwright not installed. Run: pip install playwright && playwright install chromium"

        with _browser_lock:
            try:
                if _playwright_instance is None:
                    _playwright_instance = sync_playwright().start()
                if _browser_instance is None:
                    _browser_instance = _playwright_instance.chromium.launch(headless=headless)
                if _page_instance is None:
                    _page_instance = _browser_instance.new_page()
                _page_instance.goto(url, wait_until="domcontentloaded", timeout=15000)
                title = _page_instance.title()
                return f"Navigated to: {url} (title: {title})"
            except Exception as e:
                logger.error("browser_navigate error: %s", e)
                return f"Navigation failed: {e}"

    def _get_text(self) -> str:
        global _page_instance
        if _page_instance is None:
            return "No browser page open. Use browser_navigate first."
        try:
            text = _page_instance.inner_text("body")
            if not text:
                return "Page appears empty."
            snippet = text.strip()[:3000]
            return f"Page content ({len(text)} chars):\n{snippet}"
        except Exception as e:
            return f"Could not get page text: {e}"

    def _click(self, target: str) -> str:
        global _page_instance
        if _page_instance is None:
            return "No browser page open. Use browser_navigate first."
        try:
            # Try CSS selector first, then text match
            try:
                _page_instance.click(target, timeout=5000)
            except Exception:
                _page_instance.get_by_text(target).first.click(timeout=5000)
            return f"Clicked: {target}"
        except Exception as e:
            return f"Could not click '{target}': {e}"

    def _type_into(self, selector: str, text: str) -> str:
        global _page_instance
        if _page_instance is None:
            return "No browser page open. Use browser_navigate first."
        try:
            try:
                _page_instance.fill(selector, text)
            except Exception:
                _page_instance.get_by_placeholder(selector).fill(text)
            return f"Typed into '{selector}': {text[:40]}"
        except Exception as e:
            return f"Could not type into '{selector}': {e}"

    def _screenshot(self, path: str) -> str:
        global _page_instance
        if _page_instance is None:
            return "No browser page open. Use browser_navigate first."
        try:
            import os
            os.makedirs(os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True)
            _page_instance.screenshot(path=path)
            return f"Browser screenshot saved to: {path}"
        except Exception as e:
            return f"Screenshot failed: {e}"

    def _close_browser(self) -> str:
        global _playwright_instance, _browser_instance, _page_instance
        with _browser_lock:
            try:
                if _page_instance:
                    _page_instance.close()
                    _page_instance = None
                if _browser_instance:
                    _browser_instance.close()
                    _browser_instance = None
                if _playwright_instance:
                    _playwright_instance.stop()
                    _playwright_instance = None
                return "Browser closed."
            except Exception as e:
                return f"Error closing browser: {e}"
