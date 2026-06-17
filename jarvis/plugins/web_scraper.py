"""
jarvis/plugins/web_scraper.py - Extract structured data from web pages.

Tools: scrape_table, scrape_links, scrape_text
"""
from __future__ import annotations

import logging
import urllib.parse
import urllib.request
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.web_scraper")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; Jarvis/1.0)"}


class WebScraperPlugin(Plugin):
    name = "web_scraper"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "scrape_table",
                "description": (
                    "Extract HTML tables from a webpage as readable text. "
                    "Great for Wikipedia tables, price lists, schedules, leaderboards, financial data."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "table_index": {
                            "type": "integer",
                            "description": "Which table (0-based). Omit to return all tables.",
                        },
                        "max_rows": {"type": "integer", "default": 50},
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "scrape_links",
                "description": "Extract all links from a webpage. Can filter by keyword in URL or link text.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "filter_keyword": {"type": "string"},
                        "max_links": {"type": "integer", "default": 50},
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "scrape_text",
                "description": (
                    "Extract clean readable text from a webpage, stripping all HTML. "
                    "Better than http_request for content-heavy pages."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string"},
                        "max_chars": {"type": "integer", "default": 6000},
                        "css_selector": {
                            "type": "string",
                            "description": "Target a specific element, e.g. 'article' or '#main-content'",
                        },
                    },
                    "required": ["url"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "scrape_table":
                return self._scrape_table(args)
            case "scrape_links":
                return self._scrape_links(args)
            case "scrape_text":
                return self._scrape_text(args)
        return f"Unknown web_scraper tool: {tool_name}"

    def _fetch(self, url: str) -> tuple[str | None, str | None]:
        if not url.startswith(("http://", "https://")):
            return None, f"Invalid URL: {url}"
        try:
            req = urllib.request.Request(url, headers=_HEADERS)
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.read().decode("utf-8", errors="replace"), None
        except Exception as e:
            return None, f"Fetch error: {e}"

    def _scrape_table(self, args: dict) -> str:
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            return "beautifulsoup4 not installed. Run: pip install beautifulsoup4"

        html, err = self._fetch(args["url"])
        if err:
            return err

        soup = BeautifulSoup(html, "html.parser")
        tables = soup.find_all("table")
        if not tables:
            return "No tables found on this page."

        idx = args.get("table_index")
        max_rows = int(args.get("max_rows", 50))
        targets = [tables[idx]] if idx is not None else tables

        out = []
        for i, table in enumerate(targets):
            rows = table.find_all("tr")
            out.append(f"Table {i}:")
            for row in rows[: max_rows + 1]:
                cells = [c.get_text(strip=True) for c in row.find_all(["th", "td"])]
                out.append("  | " + " | ".join(cells) + " |")
            if len(rows) > max_rows:
                out.append(f"  … ({len(rows) - max_rows} more rows)")
        return "\n".join(out) if out else "Tables found but no data extracted."

    def _scrape_links(self, args: dict) -> str:
        try:
            from bs4 import BeautifulSoup
        except ImportError:
            return "beautifulsoup4 not installed. Run: pip install beautifulsoup4"

        html, err = self._fetch(args["url"])
        if err:
            return err

        soup = BeautifulSoup(html, "html.parser")
        parsed_base = urllib.parse.urlparse(args["url"])
        keyword = args.get("filter_keyword", "").lower()
        max_links = int(args.get("max_links", 50))

        links = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if href.startswith("/"):
                href = f"{parsed_base.scheme}://{parsed_base.netloc}{href}"
            if not href.startswith("http"):
                continue
            if href in seen:
                continue
            seen.add(href)
            text = a.get_text(strip=True)
            if keyword and keyword not in href.lower() and keyword not in text.lower():
                continue
            links.append(f"{text or '(no text)'}: {href}")

        links = links[:max_links]
        return "\n".join(links) if links else "No matching links found."

    def _scrape_text(self, args: dict) -> str:
        html, err = self._fetch(args["url"])
        if err:
            return err
        max_chars = int(args.get("max_chars", 6000))
        selector = args.get("css_selector", "")

        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(html, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
                tag.decompose()
            if selector:
                el = soup.select_one(selector)
                text = el.get_text(separator="\n", strip=True) if el else f"Selector '{selector}' not found."
            else:
                text = soup.get_text(separator="\n", strip=True)
        except ImportError:
            import re
            text = re.sub(r"<[^>]+>", " ", html)
            import re as _re
            text = _re.sub(r"\s+", " ", text).strip()

        if len(text) > max_chars:
            return text[:max_chars] + f"\n… ({len(text)} chars total, truncated)"
        return text
