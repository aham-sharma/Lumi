"""
jarvis/plugins/search.py - Web search tool using DuckDuckGo HTML endpoint.

Tool: web_search(query)
  - Uses DuckDuckGo HTML search (no API key needed)
  - Returns top result snippets as a formatted string
  - Falls back to "No results found" on error
"""
from __future__ import annotations

import logging
import re
import urllib.parse
import urllib.request
from typing import Any

from ..core.plugin import Plugin
from ..core.history import record_action

logger = logging.getLogger("jarvis.search")

_SEARCH_URL = "https://html.duckduckgo.com/html/"


class SearchPlugin(Plugin):
    name = "search"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "web_search",
                "description": (
                    "Search the web for current information including news, prices, "
                    "weather, or anything that requires up-to-date data. "
                    "Use this instead of answering from memory when asked about "
                    "current events, prices, weather, or facts that may have changed."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "The search query to look up on the web.",
                        }
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "web_fetch",
                "description": (
                    "Fetch and read the text content of any URL. "
                    "Use to read articles, documentation, GitHub files, APIs, Wikipedia, etc. "
                    "Returns cleaned text from the page. For general search use web_search instead."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "The full URL to fetch, e.g. 'https://example.com/page'",
                        },
                        "max_chars": {
                            "type": "integer",
                            "description": "Maximum characters to return (default 3000)",
                            "default": 3000,
                        },
                    },
                    "required": ["url"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "web_search":
            return self._web_search(args.get("query", ""))
        if tool_name == "web_fetch":
            return self._web_fetch(args["url"], int(args.get("max_chars", 3000)))
        return f"Unknown tool: {tool_name}"

    def _web_search(self, query: str) -> str:
        """Search DuckDuckGo HTML and extract result snippets."""
        if not query:
            return "No search query provided."

        try:
            data = urllib.parse.urlencode({"q": query}).encode()
            req = urllib.request.Request(
                _SEARCH_URL,
                data=data,
                headers={"User-Agent": "Mozilla/5.0"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                html = resp.read().decode("utf-8", errors="ignore")

            # Extract result titles — the link text after <a class="result__a">
            titles = re.findall(r'result__a"[^>]*>([^<]+)', html)

            if titles:
                # Format top 3 results as a readable answer
                top = titles[:3]
                formatted = []
                for i, title in enumerate(top, 1):
                    # Decode HTML entities
                    title = re.sub(r'&#(\d+);', lambda m: chr(int(m.group(1))), title)
                    title = title.strip()
                    formatted.append(f"{i}. {title}")

                result = " | ".join(formatted)
                record_action("web_search", {"query": query}, result)
                return result

            return f"No results found for: {query}"

        except Exception as e:
            logger.error("Web search error for '%s': %s", query, e)
            return f"Search failed for '{query}': {e}"

    def _web_fetch(self, url: str, max_chars: int) -> str:
        """Fetch URL content, strip HTML tags, return clean text."""
        if not url.startswith(("http://", "https://")):
            return f"Invalid URL (must start with http:// or https://): {url}"
        try:
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
                    )
                },
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                content_type = resp.headers.get("Content-Type", "")
                raw = resp.read()

            # Detect encoding from content-type header
            encoding = "utf-8"
            if "charset=" in content_type:
                encoding = content_type.split("charset=")[-1].split(";")[0].strip()

            text = raw.decode(encoding, errors="replace")

            # If it's HTML, strip tags
            if "html" in content_type.lower() or text.strip().startswith("<"):
                # Remove script, style, nav, footer blocks
                text = re.sub(r'<(script|style|nav|footer|header)[^>]*>.*?</\1>', ' ', text, flags=re.DOTALL | re.IGNORECASE)
                # Strip remaining tags
                text = re.sub(r'<[^>]+>', ' ', text)
                # Decode HTML entities
                text = re.sub(r'&nbsp;', ' ', text)
                text = re.sub(r'&amp;', '&', text)
                text = re.sub(r'&lt;', '<', text)
                text = re.sub(r'&gt;', '>', text)
                text = re.sub(r'&quot;', '"', text)
                text = re.sub(r'&#(\d+);', lambda m: chr(int(m.group(1))), text)
                # Collapse whitespace
                text = re.sub(r'\s+', ' ', text).strip()

            if not text:
                return f"No readable content at {url}"

            if len(text) > max_chars:
                return f"Content from {url} (first {max_chars} of {len(text)} chars):\n{text[:max_chars]}…"
            return f"Content from {url}:\n{text}"

        except Exception as e:
            logger.error("web_fetch error for '%s': %s", url, e)
            return f"Could not fetch '{url}': {e}"
