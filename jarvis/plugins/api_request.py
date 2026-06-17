"""
jarvis/plugins/api_request.py - Make HTTP requests to any web API or URL.

Tools: http_request, download_file, check_website_status
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.api_request")


class ApiRequestPlugin(Plugin):
    name = "api_request"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "http_request",
                "description": (
                    "Make an HTTP GET or POST request to any URL or API endpoint. "
                    "Use to: call REST APIs, fetch JSON data, submit forms, interact with web services, "
                    "get weather from an API, check cryptocurrency prices, call any webhook, "
                    "pull data from any endpoint. Returns the response body."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {
                            "type": "string",
                            "description": "Full URL including https://, e.g. 'https://api.coinbase.com/v2/prices/BTC-USD/spot'",
                        },
                        "method": {
                            "type": "string",
                            "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                            "description": "HTTP method (default: GET)",
                            "default": "GET",
                        },
                        "headers": {
                            "type": "object",
                            "description": "Request headers as key-value pairs, e.g. {'Authorization': 'Bearer TOKEN'}",
                        },
                        "body": {
                            "type": "object",
                            "description": "Request body as JSON object (for POST/PUT)",
                        },
                        "body_text": {
                            "type": "string",
                            "description": "Raw request body string (alternative to body for non-JSON payloads)",
                        },
                        "timeout": {
                            "type": "integer",
                            "description": "Timeout in seconds (default 15)",
                            "default": 15,
                        },
                        "max_response_chars": {
                            "type": "integer",
                            "description": "Max response chars to return (default 3000)",
                            "default": 3000,
                        },
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "download_file",
                "description": (
                    "Download any file from a URL and save it to disk. "
                    "Use for: downloading PDFs, ZIPs, executables, data files, "
                    "any file linked on a website."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Direct download URL"},
                        "output": {
                            "type": "string",
                            "description": "Save path (default: Desktop with filename from URL)",
                        },
                        "open_after": {
                            "type": "boolean",
                            "description": "Open the file after downloading (default: true)",
                            "default": True,
                        },
                    },
                    "required": ["url"],
                },
            },
            {
                "name": "check_website_status",
                "description": (
                    "Check if a website or URL is online and responding. "
                    "Returns the HTTP status code and response time."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "URL to check"},
                    },
                    "required": ["url"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "http_request":
                return self._http_request(
                    url=args["url"],
                    method=args.get("method", "GET").upper(),
                    headers=args.get("headers") or {},
                    body=args.get("body"),
                    body_text=args.get("body_text", ""),
                    timeout=int(args.get("timeout", 15)),
                    max_chars=int(args.get("max_response_chars", 3000)),
                )
            case "download_file":
                return self._download_file(
                    args["url"],
                    args.get("output", ""),
                    bool(args.get("open_after", True)),
                )
            case "check_website_status":
                return self._check_status(args["url"])
        return f"Unknown api_request tool: {tool_name}"

    # ── HTTP request ──────────────────────────────────────────────────────────

    def _http_request(
        self,
        url: str,
        method: str,
        headers: dict,
        body: dict | None,
        body_text: str,
        timeout: int,
        max_chars: int,
    ) -> str:
        if not url.startswith(("http://", "https://")):
            return f"Invalid URL (must start with http:// or https://): {url}"

        import time
        start = time.time()

        # Build request body
        data = None
        req_headers = {"User-Agent": "jarvis/1.0", "Accept": "application/json, */*"}
        req_headers.update(headers or {})

        if body is not None:
            data = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif body_text:
            data = body_text.encode("utf-8")
            req_headers.setdefault("Content-Type", "text/plain")

        req = urllib.request.Request(url, data=data, headers=req_headers, method=method)

        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                status = resp.status
                content_type = resp.headers.get("Content-Type", "")
                raw = resp.read()
                elapsed = round((time.time() - start) * 1000)

            # Decode response
            encoding = "utf-8"
            if "charset=" in content_type:
                encoding = content_type.split("charset=")[-1].split(";")[0].strip()
            text = raw.decode(encoding, errors="replace")

            # Pretty-print JSON if possible
            try:
                parsed = json.loads(text)
                text = json.dumps(parsed, indent=2, ensure_ascii=False)
            except Exception:
                pass

            if len(text) > max_chars:
                text = text[:max_chars] + f"\n… ({len(text)} chars total, truncated)"

            return f"HTTP {status} ({elapsed}ms) from {url}:\n{text}"

        except urllib.error.HTTPError as e:
            try:
                err_body = e.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                err_body = str(e)
            return f"HTTP {e.code} error from {url}:\n{err_body}"
        except urllib.error.URLError as e:
            return f"Could not reach {url}: {e.reason}"
        except Exception as e:
            return f"Request failed: {e}"

    # ── Download file ─────────────────────────────────────────────────────────

    def _download_file(self, url: str, output: str, open_after: bool) -> str:
        if not url.startswith(("http://", "https://")):
            return f"Invalid URL: {url}"

        import time
        import os

        # Determine output path
        url_filename = Path(url.split("?")[0]).name or "download"
        if not url_filename:
            url_filename = "download"
        if output:
            out = Path(output).expanduser()
        else:
            out = Path.home() / "Desktop" / url_filename
        out.parent.mkdir(parents=True, exist_ok=True)

        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "Mozilla/5.0"}
            )
            start = time.time()
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = resp.read()
            elapsed = round(time.time() - start, 1)

            out.write_bytes(data)
            size_kb = len(data) // 1024

            if open_after:
                try:
                    if os.name == "nt":
                        os.startfile(str(out))
                    else:
                        import subprocess
                        subprocess.Popen(["xdg-open", str(out)])
                except Exception:
                    pass

            return f"Downloaded {size_kb}KB in {elapsed}s → {out}"
        except Exception as e:
            return f"Download failed: {e}"

    # ── Check status ──────────────────────────────────────────────────────────

    def _check_status(self, url: str) -> str:
        import time
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        try:
            start = time.time()
            req = urllib.request.Request(url, headers={"User-Agent": "jarvis/1.0"}, method="HEAD")
            with urllib.request.urlopen(req, timeout=10) as resp:
                status = resp.status
                elapsed = round((time.time() - start) * 1000)
            return f"{url} is UP — HTTP {status} ({elapsed}ms response time)."
        except urllib.error.HTTPError as e:
            elapsed = round((time.time() - start) * 1000)
            return f"{url} returned HTTP {e.code} ({elapsed}ms)."
        except Exception as e:
            return f"{url} appears DOWN or unreachable: {e}"
