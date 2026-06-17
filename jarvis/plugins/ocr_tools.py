"""
jarvis/plugins/ocr_tools.py - Fast local OCR via pytesseract.

Reads text from screen or image files in ~200ms with no API call.
Use this instead of computer_scroll_and_read when you just need text — it's 30x faster.

Install: pip install pytesseract
         Download Tesseract from: https://github.com/UB-Mannheim/tesseract/wiki
         Set TESSDATA_PREFIX or install to default path.
"""
from __future__ import annotations

import logging
import os
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.ocr")


class OcrToolsPlugin(Plugin):
    name = "ocr_tools"

    def startup(self) -> None:
        try:
            import pytesseract
            # Common Windows Tesseract install path
            if os.name == "nt" and not os.getenv("TESSDATA_PREFIX"):
                candidates = [
                    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                ]
                for path in candidates:
                    if os.path.exists(path):
                        pytesseract.pytesseract.tesseract_cmd = path
                        break
            pytesseract.get_tesseract_version()
            logger.info("OCR tools ready (pytesseract).")
        except Exception as e:
            logger.warning("pytesseract not ready: %s — install Tesseract from https://github.com/UB-Mannheim/tesseract/wiki", e)

    def tools(self) -> list[dict]:
        return [
            {
                "name": "ocr_screen",
                "description": (
                    "Instantly read ALL text visible on screen using local OCR (~200ms, no API call). "
                    "Use this instead of computer_scroll_and_read when you just need to read text — "
                    "it is 30x faster. Returns everything printed on screen right now."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "lang": {
                            "type": "string",
                            "description": "Tesseract language code, e.g. 'eng', 'hin+eng'. Default: eng",
                            "default": "eng",
                        },
                    },
                },
            },
            {
                "name": "ocr_region",
                "description": (
                    "OCR a specific rectangular region of the screen. "
                    "Faster and more precise than full-screen OCR. "
                    "Use when you know which part of the screen has the text you need."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer", "description": "Left edge in pixels"},
                        "y": {"type": "integer", "description": "Top edge in pixels"},
                        "width": {"type": "integer", "description": "Width in pixels"},
                        "height": {"type": "integer", "description": "Height in pixels"},
                        "lang": {"type": "string", "default": "eng"},
                    },
                    "required": ["x", "y", "width", "height"],
                },
            },
            {
                "name": "ocr_image_file",
                "description": "Extract all text from an image file (PNG, JPG, BMP, TIFF) using OCR.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Absolute path to the image file"},
                        "lang": {"type": "string", "default": "eng"},
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        try:
            import pytesseract
            from PIL import Image
        except ImportError:
            return "pytesseract or Pillow not installed. Run: pip install pytesseract pillow"

        lang = args.get("lang", "eng")

        match tool_name:
            case "ocr_screen":
                return self._ocr_screen(pytesseract, lang)
            case "ocr_region":
                return self._ocr_region(pytesseract, args, lang)
            case "ocr_image_file":
                return self._ocr_file(pytesseract, Image, args["path"], lang)
            case _:
                return f"Unknown OCR tool: {tool_name}"

    def _ocr_screen(self, tess: Any, lang: str) -> str:
        try:
            import pyautogui
            screenshot = pyautogui.screenshot()
            text = tess.image_to_string(screenshot, lang=lang).strip()
            if not text:
                return "No text found on screen."
            return f"Screen text ({len(text)} chars):\n{text}"
        except Exception as e:
            logger.error("ocr_screen error: %s", e)
            return f"OCR failed: {e}"

    def _ocr_region(self, tess: Any, args: dict, lang: str) -> str:
        try:
            import pyautogui
            x, y, w, h = int(args["x"]), int(args["y"]), int(args["width"]), int(args["height"])
            screenshot = pyautogui.screenshot()
            region = screenshot.crop((x, y, x + w, y + h))
            text = tess.image_to_string(region, lang=lang).strip()
            if not text:
                return "No text found in this region."
            return f"Region text:\n{text}"
        except Exception as e:
            logger.error("ocr_region error: %s", e)
            return f"OCR region failed: {e}"

    def _ocr_file(self, tess: Any, Image: Any, path: str, lang: str) -> str:
        try:
            if not os.path.exists(path):
                return f"File not found: {path}"
            img = Image.open(path)
            text = tess.image_to_string(img, lang=lang).strip()
            if not text:
                return "No text found in image."
            return f"Image text ({len(text)} chars):\n{text}"
        except Exception as e:
            logger.error("ocr_file error: %s", e)
            return f"OCR file failed: {e}"
