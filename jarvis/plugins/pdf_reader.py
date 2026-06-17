"""
jarvis/plugins/pdf_reader.py - Read, search, and extract text from PDF files.

Uses pypdf (already in requirements). No extra install needed.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.pdf")


class PdfReaderPlugin(Plugin):
    name = "pdf_reader"

    def startup(self) -> None:
        try:
            import pypdf  # noqa: F401
            logger.info("PDF reader ready (pypdf).")
        except ImportError:
            logger.warning("pypdf not installed. Run: pip install pypdf")

    def tools(self) -> list[dict]:
        return [
            {
                "name": "read_pdf",
                "description": (
                    "Extract all text from a PDF file. Returns the full text content. "
                    "Use for reading reports, contracts, invoices, or any PDF document."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the PDF file"},
                        "pages": {
                            "type": "string",
                            "description": "Page range to read, e.g. '1-5', '3', 'all'. Default: all",
                            "default": "all",
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "pdf_info",
                "description": "Get PDF metadata: page count, title, author, creation date, file size.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the PDF file"},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "search_pdf",
                "description": (
                    "Search for a keyword or phrase in a PDF file. "
                    "Returns matching lines and the page numbers where they appear."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the PDF file"},
                        "keyword": {"type": "string", "description": "Word or phrase to search for"},
                    },
                    "required": ["path", "keyword"],
                },
            },
            {
                "name": "pdf_to_text_file",
                "description": "Extract all text from a PDF and save it as a .txt file on the Desktop.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the PDF file"},
                        "output": {
                            "type": "string",
                            "description": "Output .txt file path (default: Desktop/<pdf_name>.txt)",
                        },
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        try:
            import pypdf
        except ImportError:
            return "pypdf not installed. Run: pip install pypdf"

        match tool_name:
            case "read_pdf":
                return self._read(pypdf, args["path"], args.get("pages", "all"))
            case "pdf_info":
                return self._info(pypdf, args["path"])
            case "search_pdf":
                return self._search(pypdf, args["path"], args["keyword"])
            case "pdf_to_text_file":
                return self._to_file(pypdf, args["path"], args.get("output"))
            case _:
                return f"Unknown pdf_reader tool: {tool_name}"

    def _open(self, pypdf: Any, path: str):
        if not os.path.exists(path):
            raise FileNotFoundError(f"PDF not found: {path}")
        return pypdf.PdfReader(path)

    def _parse_pages(self, pages_str: str, total: int) -> list[int]:
        if pages_str in ("all", "", None):
            return list(range(total))
        pages_str = pages_str.strip()
        if "-" in pages_str:
            start, end = pages_str.split("-", 1)
            return list(range(int(start) - 1, min(int(end), total)))
        try:
            return [int(pages_str) - 1]
        except ValueError:
            return list(range(total))

    def _read(self, pypdf: Any, path: str, pages_str: str) -> str:
        try:
            reader = self._open(pypdf, path)
            page_indices = self._parse_pages(pages_str, len(reader.pages))
            parts = []
            for i in page_indices:
                text = reader.pages[i].extract_text() or ""
                if text.strip():
                    parts.append(f"[Page {i + 1}]\n{text.strip()}")
            if not parts:
                return "No text found in PDF (may be a scanned/image PDF — try ocr_image_file instead)."
            full = "\n\n".join(parts)
            return f"PDF text ({len(full)} chars, {len(parts)} pages):\n{full[:4000]}"
        except Exception as e:
            return f"PDF read failed: {e}"

    def _info(self, pypdf: Any, path: str) -> str:
        try:
            reader = self._open(pypdf, path)
            meta = reader.metadata or {}
            size_kb = os.path.getsize(path) // 1024
            lines = [
                f"File: {os.path.basename(path)} ({size_kb} KB)",
                f"Pages: {len(reader.pages)}",
                f"Title: {meta.get('/Title', 'N/A')}",
                f"Author: {meta.get('/Author', 'N/A')}",
                f"Created: {meta.get('/CreationDate', 'N/A')}",
            ]
            return "\n".join(lines)
        except Exception as e:
            return f"PDF info failed: {e}"

    def _search(self, pypdf: Any, path: str, keyword: str) -> str:
        try:
            reader = self._open(pypdf, path)
            results = []
            kw = keyword.lower()
            for i, page in enumerate(reader.pages):
                text = page.extract_text() or ""
                for line in text.splitlines():
                    if kw in line.lower():
                        results.append(f"Page {i + 1}: {line.strip()}")
            if not results:
                return f"'{keyword}' not found in PDF."
            return f"Found {len(results)} match(es) for '{keyword}':\n" + "\n".join(results[:30])
        except Exception as e:
            return f"PDF search failed: {e}"

    def _to_file(self, pypdf: Any, path: str, output: str | None) -> str:
        try:
            reader = self._open(pypdf, path)
            if not output:
                desktop = os.path.join(os.path.expanduser("~"), "Desktop")
                basename = os.path.splitext(os.path.basename(path))[0]
                output = os.path.join(desktop, f"{basename}.txt")
            text = "\n\n".join(
                f"[Page {i + 1}]\n{page.extract_text() or ''}" for i, page in enumerate(reader.pages)
            )
            with open(output, "w", encoding="utf-8") as f:
                f.write(text)
            return f"PDF text saved to: {output}"
        except Exception as e:
            return f"PDF to text failed: {e}"
