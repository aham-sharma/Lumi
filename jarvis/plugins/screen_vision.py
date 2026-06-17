"""
jarvis/plugins/screen_vision.py — Screen reading via OCR and Gemini Vision.

Capabilities:
  - "What's on my screen?" → Gemini Vision describes the screen
  - "Read the text on screen" → Tesseract OCR extracts text
  - "What does this error say?" → OCR + Gemini summarizes

Dependencies:
  pip install pyautogui Pillow pytesseract
  Also install Tesseract: https://github.com/UB-Mannheim/tesseract/wiki (Windows)
  or: sudo apt install tesseract-ocr (Linux)

Environment:
  GEMINI_API_KEY must be set in .env (uses same key as main AI)
"""
from __future__ import annotations

import base64
import io
import logging
import os
import tempfile
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.vision")

# Constants
MAX_IMAGE_SIZE = 4 * 1024 * 1024  # 4MB for Gemini API
GEMINI_VISION_MODEL = "gemini-2.5-flash"


class ScreenVisionPlugin(Plugin):
    name = "screen_vision"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "describe_screen",
                "description": (
                    "Take a screenshot and use AI Vision to describe what's on the screen. "
                    "Use when user asks 'what's on my screen', 'what does this say', "
                    "'read this error', 'what am I looking at', 'analyze my screen'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "Specific question about the screen, e.g. 'What error is shown?' or 'Summarize this page'",
                            "default": "Describe what is on the screen.",
                        },
                    },
                },
            },
            {
                "name": "screen_read_text",
                "description": (
                    "Extract all visible text from the screen using OCR. "
                    "Faster and more accurate than vision for pure text extraction. "
                    "Use when user says 'read the text on screen', 'copy this text', 'what does it say'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "region": {
                            "type": "string",
                            "enum": ["full", "top", "bottom", "left", "right", "center"],
                            "description": "Which part of the screen to read",
                            "default": "full",
                        },
                    },
                },
            },
            {
                "name": "read_image_file",
                "description": "Read and describe the contents of an image file on disk.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Full path to the image file"},
                        "question": {"type": "string", "default": "Describe this image."},
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "describe_screen":
                return self._describe_screen(args.get("question", "Describe what is on the screen."))
            case "screen_read_text":
                return self._ocr_screen(args.get("region", "full"))
            case "read_image_file":
                return self._read_image(args["path"], args.get("question", "Describe this image."))
        return "Unknown vision command."

    # ── Screenshot + Gemini Vision ─────────────────────────────────────────────
    def _describe_screen(self, question: str) -> str:
        tmp_path = None
        try:
            import pyautogui
            from PIL import Image

            img = pyautogui.screenshot()
            # Downscale to reduce API cost while keeping readability
            w, h = img.size
            if w > 1920:
                img = img.resize((1920, int(h * 1920 / w)), Image.LANCZOS)

            with tempfile.NamedTemporaryFile(delete=False, suffix=".jpg") as tmp:
                tmp_path = tmp.name
            img.save(tmp_path, "JPEG", quality=85)

            return self._analyze_image(tmp_path, question)

        except ImportError as e:
            return f"Missing dependency: {e}. pip install pyautogui Pillow"
        except Exception as e:
            logger.error("Screen capture failed: %s", e)
            return f"Could not capture screen: {e}"
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    def _analyze_image(self, path: str, question: str) -> str:
        """Send image to Gemini Vision and return description."""
        try:
            from google import genai
            from google.genai import types

            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                return "GEMINI_API_KEY not set. Check your .env file."

            client = genai.Client(api_key=api_key)

            # Read and encode image
            with open(path, "rb") as f:
                image_data = f.read()

            # Check size and compress if needed
            if len(image_data) > MAX_IMAGE_SIZE:
                from PIL import Image
                img = Image.open(io.BytesIO(image_data))
                # Reduce size while maintaining aspect ratio
                max_dim = 1024
                if img.width > max_dim or img.height > max_dim:
                    ratio = min(max_dim / img.width, max_dim / img.height)
                    new_size = (int(img.width * ratio), int(img.height * ratio))
                    img = img.resize(new_size, Image.LANCZOS)
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=80)
                image_data = buf.getvalue()

            # Detect image type
            ext = Path(path).suffix.lower()
            mime_type = {
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".webp": "image/webp",
            }.get(ext, "image/jpeg")

            # Create content with image and text
            response = client.models.generate_content(
                model=GEMINI_VISION_MODEL,
                contents=[
                    types.Part.from_bytes(data=image_data, mime_type=mime_type),
                    question,
                ],
                config=types.GenerateContentConfig(
                    max_output_tokens=500,
                    temperature=0.4,
                ),
            )

            return response.text.strip() if response.text else "I couldn't analyze the image."

        except ImportError:
            return "google-genai not installed. Run: pip install google-genai"
        except Exception as e:
            logger.error("Vision API error: %s", e)
            return f"Vision analysis failed: {e}"

    # ── OCR ───────────────────────────────────────────────────────────────────
    def _ocr_screen(self, region: str = "full") -> str:
        try:
            import pyautogui
            import pytesseract
            from PIL import Image

            img = pyautogui.screenshot()
            w, h = img.size

            # Crop to region
            crops = {
                "full":   (0, 0, w, h),
                "top":    (0, 0, w, h // 2),
                "bottom": (0, h // 2, w, h),
                "left":   (0, 0, w // 2, h),
                "right":  (w // 2, 0, w, h),
                "center": (w // 4, h // 4, 3 * w // 4, 3 * h // 4),
            }
            img = img.crop(crops.get(region, (0, 0, w, h)))

            text = pytesseract.image_to_string(img).strip()
            if not text:
                return "No text found on screen."

            # Trim to reasonable length for speech
            if len(text) > 600:
                return f"Found text (first 600 chars): {text[:600]}…"
            return f"Screen text: {text}"

        except ImportError as e:
            return (
                f"Missing dependency: {e}. "
                "pip install pytesseract Pillow pyautogui — "
                "and install Tesseract: https://github.com/UB-Mannheim/tesseract/wiki"
            )
        except Exception as e:
            return f"OCR failed: {e}"

    # ── Read image file ────────────────────────────────────────────────────────
    def _read_image(self, path: str, question: str) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"Image not found: {path}"
        return self._analyze_image(str(p), question)
