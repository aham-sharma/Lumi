"""
jarvis/plugins/computer_use.py - Mouse, keyboard, and vision-guided computer control.

This plugin gives Jarvis the ability to operate the computer UI directly when
existing tools are insufficient. All interactions use pyautogui. Vision-guided
clicking uses Gemini Vision internally (same pattern as screen_vision.py).

FAILSAFE: Move the mouse to the top-left corner (0,0) to abort any ongoing action.
"""
from __future__ import annotations

import io
import logging
import os
import re
import time
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.computer_use")

GEMINI_VISION_MODEL = "gemini-2.5-flash"


class ComputerUsePlugin(Plugin):
    name = "computer_use"

    def startup(self) -> None:
        try:
            import pyautogui
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
            logger.info("ComputerUsePlugin ready (FAILSAFE=True, PAUSE=0.05s)")
        except ImportError:
            logger.warning("pyautogui not installed — computer_use tools will fail.")

    def tools(self) -> list[dict]:
        return [
            {
                "name": "computer_click",
                "description": (
                    "Click the mouse at (x, y) on screen. Use for pressing buttons, links, icons, "
                    "checkboxes, or any clickable UI element when you know its coordinates. "
                    "For elements you can describe but can't pinpoint, use computer_find_and_click."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer", "description": "Screen X coordinate in pixels"},
                        "y": {"type": "integer", "description": "Screen Y coordinate in pixels"},
                        "button": {
                            "type": "string",
                            "enum": ["left", "right", "middle"],
                            "description": "Mouse button to use",
                            "default": "left",
                        },
                        "double": {
                            "type": "boolean",
                            "description": "True for double-click",
                            "default": False,
                        },
                    },
                    "required": ["x", "y"],
                },
            },
            {
                "name": "computer_move",
                "description": "Move the mouse cursor to (x, y) without clicking.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer", "description": "Target X coordinate"},
                        "y": {"type": "integer", "description": "Target Y coordinate"},
                        "duration": {
                            "type": "number",
                            "description": "Seconds to animate movement (default 0.3)",
                            "default": 0.3,
                        },
                    },
                    "required": ["x", "y"],
                },
            },
            {
                "name": "computer_drag",
                "description": (
                    "Click and drag from (x1, y1) to (x2, y2). "
                    "Use for sliders, drag-and-drop, window repositioning, or text selection."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x1": {"type": "integer", "description": "Drag start X"},
                        "y1": {"type": "integer", "description": "Drag start Y"},
                        "x2": {"type": "integer", "description": "Drag end X"},
                        "y2": {"type": "integer", "description": "Drag end Y"},
                        "duration": {
                            "type": "number",
                            "description": "Seconds for the drag animation (default 0.5)",
                            "default": 0.5,
                        },
                    },
                    "required": ["x1", "y1", "x2", "y2"],
                },
            },
            {
                "name": "computer_scroll",
                "description": (
                    "Scroll the mouse wheel at a position. "
                    "Use to scroll pages, lists, dropdowns, or any scrollable area."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "direction": {
                            "type": "string",
                            "enum": ["up", "down", "left", "right"],
                            "description": "Scroll direction",
                        },
                        "amount": {
                            "type": "integer",
                            "description": "Number of scroll steps (default 3)",
                            "default": 3,
                        },
                        "x": {
                            "type": "integer",
                            "description": "X coordinate to scroll at; omit to use current position",
                        },
                        "y": {
                            "type": "integer",
                            "description": "Y coordinate to scroll at; omit to use current position",
                        },
                    },
                    "required": ["direction"],
                },
            },
            {
                "name": "computer_key",
                "description": (
                    "Press a single keyboard key. "
                    "Key names: enter, escape, tab, backspace, delete, home, end, "
                    "pageup, pagedown, up, down, left, right, f1–f12, space, etc."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "key": {
                            "type": "string",
                            "description": "Key name, e.g. 'enter', 'escape', 'tab', 'f5'",
                        },
                    },
                    "required": ["key"],
                },
            },
            {
                "name": "computer_hotkey",
                "description": (
                    "Press a keyboard shortcut (multiple keys simultaneously). "
                    "Examples: ['ctrl', 's'] to save, ['alt', 'f4'] to close, "
                    "['ctrl', 'shift', 't'] to reopen tab, ['win', 'd'] to show desktop."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "keys": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of key names to press simultaneously",
                        },
                    },
                    "required": ["keys"],
                },
            },
            {
                "name": "computer_find_and_click",
                "description": (
                    "Take a screenshot, use Gemini Vision to locate a described UI element, "
                    "then click it. Use when you cannot determine coordinates in advance. "
                    "Examples: 'the Submit button', 'the search bar', 'the X close icon', "
                    "'the Notepad window title bar'. Verifies the click automatically."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "description": {
                            "type": "string",
                            "description": "Natural language description of the element to click",
                        },
                        "button": {
                            "type": "string",
                            "enum": ["left", "right", "middle"],
                            "default": "left",
                        },
                        "double": {
                            "type": "boolean",
                            "description": "True for double-click",
                            "default": False,
                        },
                    },
                    "required": ["description"],
                },
            },
            {
                "name": "computer_type",
                "description": (
                    "Type text into the currently focused field or window. "
                    "Always click the target field first with computer_find_and_click or computer_click, "
                    "then use this tool to type into it. "
                    "Use for search bars, input fields, text areas, address bars, etc."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "The text to type",
                        },
                        "interval": {
                            "type": "number",
                            "description": "Seconds between each keystroke (default 0.02 for natural speed)",
                            "default": 0.02,
                        },
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "computer_wait",
                "description": (
                    "Pause for N seconds between UI actions to let the application respond. "
                    "Use after opening apps, dialogs, or web pages before the next action."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "seconds": {
                            "type": "number",
                            "description": "Duration in seconds (max 30)",
                            "default": 1.0,
                        },
                    },
                    "required": ["seconds"],
                },
            },
            {
                "name": "computer_scroll_and_read",
                "description": (
                    "Scroll through a page/chat/document and read ALL the content across multiple screens. "
                    "Use this to read an entire WhatsApp chat, a long webpage, a document, or any scrollable content. "
                    "Scrolls N times in the given direction, capturing and reading text at each scroll position. "
                    "Returns all accumulated text across every scroll position — much better than a single screenshot."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "direction": {
                            "type": "string",
                            "enum": ["up", "down"],
                            "description": "Which direction to scroll",
                            "default": "up",
                        },
                        "scrolls": {
                            "type": "integer",
                            "description": "How many times to scroll (default 5, max 15)",
                            "default": 5,
                        },
                        "question": {
                            "type": "string",
                            "description": "What to extract from each screen, e.g. 'Extract all messages, prices, or data visible'",
                            "default": "Read and extract all text and data visible on screen.",
                        },
                        "scroll_amount": {
                            "type": "integer",
                            "description": "Scroll wheel clicks per scroll step (default 5)",
                            "default": 5,
                        },
                    },
                    "required": ["direction"],
                },
            },
            {
                "name": "computer_read_region",
                "description": (
                    "Take a screenshot of a specific rectangular region of the screen and read its content. "
                    "More precise than full-screen reading. Use to read a chat panel, a specific column, "
                    "a dialog box, or any defined area without distraction from the rest of the screen."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer", "description": "Left edge of the region in pixels"},
                        "y": {"type": "integer", "description": "Top edge of the region in pixels"},
                        "width": {"type": "integer", "description": "Width of the region in pixels"},
                        "height": {"type": "integer", "description": "Height of the region in pixels"},
                        "question": {
                            "type": "string",
                            "description": "What to extract from this region",
                            "default": "Read and extract all text and data in this area.",
                        },
                    },
                    "required": ["x", "y", "width", "height"],
                },
            },
            {
                "name": "computer_select_all_copy",
                "description": (
                    "Select all content in the focused window/field (Ctrl+A) and copy it (Ctrl+C), "
                    "then return the clipboard contents. "
                    "Use to quickly grab all text from a text editor, chat window, browser page, etc."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "computer_screenshot_and_describe",
                "description": (
                    "Take a fresh screenshot and describe what is on screen. "
                    "More efficient than using describe_screen separately. "
                    "Use to verify UI state before or after performing computer actions."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "What to look for or ask about the screen",
                            "default": "Describe what is currently on screen.",
                        },
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        try:
            import pyautogui
        except ImportError:
            return "pyautogui is not installed. Run: pip install pyautogui"

        try:
            match tool_name:
                case "computer_click":
                    return self._click(
                        args["x"], args["y"],
                        args.get("button", "left"),
                        bool(args.get("double", False)),
                    )
                case "computer_move":
                    return self._move(args["x"], args["y"], float(args.get("duration", 0.3)))
                case "computer_drag":
                    return self._drag(
                        args["x1"], args["y1"], args["x2"], args["y2"],
                        float(args.get("duration", 0.5)),
                    )
                case "computer_scroll":
                    return self._scroll(
                        args["direction"],
                        int(args.get("amount", 3)),
                        args.get("x"), args.get("y"),
                    )
                case "computer_type":
                    return self._type(args["text"], float(args.get("interval", 0.02)))
                case "computer_key":
                    return self._key(args["key"])
                case "computer_hotkey":
                    return self._hotkey(args["keys"])
                case "computer_find_and_click":
                    return self._find_and_click(
                        args["description"],
                        args.get("button", "left"),
                        bool(args.get("double", False)),
                    )
                case "computer_wait":
                    return self._wait(float(args.get("seconds", 1.0)))
                case "computer_scroll_and_read":
                    return self._scroll_and_read(
                        args.get("direction", "up"),
                        min(int(args.get("scrolls", 5)), 15),
                        args.get("question", "Read and extract all text and data visible on screen."),
                        int(args.get("scroll_amount", 5)),
                    )
                case "computer_read_region":
                    return self._read_region(
                        int(args["x"]), int(args["y"]),
                        int(args["width"]), int(args["height"]),
                        args.get("question", "Read and extract all text and data in this area."),
                    )
                case "computer_select_all_copy":
                    return self._select_all_copy()
                case "computer_screenshot_and_describe":
                    return self._screenshot_and_describe(
                        args.get("question", "Describe what is currently on screen.")
                    )
                case _:
                    return f"Unknown computer_use tool: {tool_name}"
        except Exception as e:  # includes pyautogui.FailSafeException
            if "FailSafe" in type(e).__name__:
                return "Computer control aborted — FAILSAFE triggered (mouse moved to corner)."
            logger.error("computer_use error in %s: %s", tool_name, e)
            return f"Computer control error: {e}"

    # ── Individual action implementations ─────────────────────────────────────

    def _click(self, x: int, y: int, button: str, double: bool) -> str:
        import pyautogui
        if double:
            pyautogui.doubleClick(x, y, button=button)
        else:
            pyautogui.click(x, y, button=button)
        action = "Double-clicked" if double else "Clicked"
        return f"{action} {button} at ({x}, {y})."

    def _move(self, x: int, y: int, duration: float) -> str:
        import pyautogui
        pyautogui.moveTo(x, y, duration=duration)
        return f"Mouse moved to ({x}, {y})."

    def _drag(self, x1: int, y1: int, x2: int, y2: int, duration: float) -> str:
        import pyautogui
        pyautogui.moveTo(x1, y1, duration=0.2)
        pyautogui.dragTo(x2, y2, duration=duration, button="left")
        return f"Dragged from ({x1}, {y1}) to ({x2}, {y2})."

    def _scroll(self, direction: str, amount: int, x: Any, y: Any) -> str:
        import pyautogui
        kwargs: dict[str, Any] = {}
        if x is not None:
            kwargs["x"] = int(x)
        if y is not None:
            kwargs["y"] = int(y)

        if direction in ("up", "down"):
            clicks = amount if direction == "up" else -amount
            pyautogui.scroll(clicks, **kwargs)
        else:
            clicks = amount if direction == "right" else -amount
            pyautogui.hscroll(clicks, **kwargs)
        return f"Scrolled {direction} {amount} steps."

    def _type(self, text: str, interval: float) -> str:
        import pyautogui
        pyautogui.typewrite(text, interval=max(0.0, interval))
        preview = text[:40] + ("…" if len(text) > 40 else "")
        return f"Typed: '{preview}'."

    def _key(self, key: str) -> str:
        import pyautogui
        pyautogui.press(key)
        return f"Pressed key: {key}."

    def _hotkey(self, keys: list[str]) -> str:
        import pyautogui
        pyautogui.hotkey(*keys)
        return f"Pressed hotkey: {'+'.join(keys)}."

    def _wait(self, seconds: float) -> str:
        seconds = min(seconds, 30.0)
        time.sleep(seconds)
        return f"Waited {seconds:.1f} seconds."

    # ── Vision-guided click ────────────────────────────────────────────────────

    def _find_and_click(self, description: str, button: str, double: bool) -> str:
        import pyautogui
        from PIL import Image

        # Step 1: Capture current screen
        screen = pyautogui.screenshot()
        actual_w, actual_h = pyautogui.size()
        orig_w, orig_h = screen.size

        # Step 2: Downscale for Vision API (preserve aspect ratio)
        max_w, max_h = 1280, 720
        scale_x = scale_y = 1.0
        if orig_w > max_w or orig_h > max_h:
            ratio = min(max_w / orig_w, max_h / orig_h)
            new_w = int(orig_w * ratio)
            new_h = int(orig_h * ratio)
            screen = screen.resize((new_w, new_h), Image.LANCZOS)
            scale_x = orig_w / new_w
            scale_y = orig_h / new_h

        # Encode to PNG bytes
        buf = io.BytesIO()
        screen.save(buf, "PNG")
        image_data = buf.getvalue()
        vis_w, vis_h = screen.size

        # Step 3: Ask Gemini where the element is
        coords = self._gemini_find_element(image_data, description, vis_w, vis_h)
        if coords is None:
            return f"Could not find '{description}' on screen."

        vis_x, vis_y = coords

        # Step 4: Scale coordinates back to actual screen resolution
        click_x = int(vis_x * scale_x)
        click_y = int(vis_y * scale_y)

        # Clamp to screen bounds just in case
        click_x = max(0, min(click_x, actual_w - 1))
        click_y = max(0, min(click_y, actual_h - 1))

        # Step 5: Execute the click
        if double:
            pyautogui.doubleClick(click_x, click_y, button=button)
        else:
            pyautogui.click(click_x, click_y, button=button)
        time.sleep(0.4)

        # Step 6: Verify with a quick follow-up screenshot
        verify_note = self._gemini_verify_click(description)
        action = "Double-clicked" if double else "Clicked"
        return (
            f"{action} '{description}' at ({click_x}, {click_y}). "
            f"Verification: {verify_note}"
        )

    def _gemini_find_element(
        self, image_data: bytes, description: str, img_w: int, img_h: int
    ) -> tuple[int, int] | None:
        """Ask Gemini Vision for the pixel coordinates of a UI element."""
        import concurrent.futures

        def _call() -> tuple[int, int] | None:
            try:
                from google import genai
                from google.genai import types

                api_key = os.getenv("GEMINI_API_KEY")
                if not api_key:
                    return None

                client = genai.Client(api_key=api_key)
                prompt = (
                    f"This screenshot is {img_w}x{img_h} pixels. "
                    f"Find the center pixel of: {description}. "
                    "Reply with ONLY 'x=NNN y=NNN' (two integers). "
                    "If the element is not visible reply with ONLY 'not found'. "
                    "No other words."
                )
                response = client.models.generate_content(
                    model=GEMINI_VISION_MODEL,
                    contents=[
                        types.Part.from_bytes(data=image_data, mime_type="image/png"),
                        prompt,
                    ],
                    config=types.GenerateContentConfig(
                        max_output_tokens=50,
                        temperature=0.0,
                    ),
                )
                raw = (response.text or "").strip().lower()
                logger.debug("Vision find-element raw: '%s'", raw)
                if "not found" in raw:
                    return None
                # Accept: "x=512 y=384", "512 384", "512, 384", "(512, 384)"
                m = re.search(r"x\s*=\s*(\d+)[,\s]+y\s*=\s*(\d+)", raw)
                if not m:
                    m = re.search(r"(\d{2,4})[,\s]+(\d{2,4})", raw)
                if not m:
                    logger.warning("Vision returned unexpected format: '%s'", raw)
                    return None
                return int(m.group(1)), int(m.group(2))
            except Exception as e:
                logger.error("Gemini find-element failed: %s", e)
                return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            future = ex.submit(_call)
            try:
                return future.result(timeout=40.0)
            except concurrent.futures.TimeoutError:
                logger.warning("Vision find-element timed out")
                return None

    def _gemini_verify_click(self, description: str) -> str:
        """Take a fresh screenshot and ask Gemini if the click appeared to succeed."""
        try:
            import pyautogui
            from google import genai
            from google.genai import types

            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                return "verification skipped (no API key)."

            screen = pyautogui.screenshot()
            buf = io.BytesIO()
            screen.save(buf, "PNG")
            image_data = buf.getvalue()

            client = genai.Client(api_key=api_key)
            prompt = (
                f"After clicking '{description}', did the UI change or respond? "
                "One short sentence."
            )
            response = client.models.generate_content(
                model=GEMINI_VISION_MODEL,
                contents=[
                    types.Part.from_bytes(data=image_data, mime_type="image/png"),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    max_output_tokens=60,
                    temperature=0.2,
                ),
            )
            return (response.text or "").strip()
        except Exception as e:
            logger.warning("Verification failed: %s", e)
            return "verification unavailable."

    # ── Scroll and read ───────────────────────────────────────────────────────

    def _scroll_and_read(
        self, direction: str, scrolls: int, question: str, scroll_amount: int
    ) -> str:
        import pyautogui
        collected: list[str] = []

        for i in range(scrolls):
            # Scroll
            clicks = scroll_amount if direction == "up" else -scroll_amount
            pyautogui.scroll(clicks)
            time.sleep(0.6)  # Let content settle after scroll

            # Screenshot and read
            screen = pyautogui.screenshot()
            buf = io.BytesIO()
            screen.save(buf, "PNG")
            image_data = buf.getvalue()

            text = self._gemini_read_image(image_data, question)
            if text:
                collected.append(f"[Scroll {i + 1}]\n{text}")

        if not collected:
            return "Could not read any content while scrolling."

        return (
            f"Content collected across {len(collected)} scroll positions "
            f"(direction: {direction}):\n\n"
            + "\n\n---\n\n".join(collected)
        )

    # ── Read screen region ────────────────────────────────────────────────────

    def _read_region(self, x: int, y: int, width: int, height: int, question: str) -> str:
        import pyautogui
        from PIL import Image

        screen = pyautogui.screenshot()
        actual_w, actual_h = screen.size

        # Clamp to screen bounds
        x = max(0, min(x, actual_w - 1))
        y = max(0, min(y, actual_h - 1))
        x2 = min(x + width, actual_w)
        y2 = min(y + height, actual_h)

        region = screen.crop((x, y, x2, y2))
        buf = io.BytesIO()
        region.save(buf, "PNG")
        image_data = buf.getvalue()

        text = self._gemini_read_image(image_data, question)
        return text or "No content found in this region."

    def _gemini_read_image(self, image_data: bytes, question: str, timeout: float = 40.0) -> str:
        """Call Gemini Vision on raw PNG bytes. Times out after `timeout` seconds to keep scroll loops moving."""
        import concurrent.futures

        def _call():
            from google import genai
            from google.genai import types

            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                return ""
            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model=GEMINI_VISION_MODEL,
                contents=[
                    types.Part.from_bytes(data=image_data, mime_type="image/png"),
                    question,
                ],
                config=types.GenerateContentConfig(
                    max_output_tokens=800,
                    temperature=0.2,
                ),
            )
            return (response.text or "").strip()

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            future = ex.submit(_call)
            try:
                return future.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                logger.warning("Gemini Vision call timed out after %.0fs — skipping frame", timeout)
                return ""
            except Exception as e:
                logger.error("Gemini read failed: %s", e)
                return ""

    # ── Select all and copy ───────────────────────────────────────────────────

    def _select_all_copy(self) -> str:
        import pyautogui
        try:
            import pyperclip
        except ImportError:
            return "pyperclip not installed. Run: pip install pyperclip"

        # Clear clipboard first so we can detect if copy worked
        try:
            pyperclip.copy("")
        except Exception:
            pass

        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.3)
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.4)

        try:
            text = pyperclip.paste()
        except Exception as e:
            return f"Could not read clipboard after copy: {e}"

        if not text:
            return "Select-all-copy ran but clipboard is empty (nothing was selected, or app doesn't support it)."

        preview = text[:200] + ("…" if len(text) > 200 else "")
        return f"Copied {len(text)} characters to clipboard.\nContent preview: {preview}"

    # ── Screenshot + describe ──────────────────────────────────────────────────

    def _screenshot_and_describe(self, question: str) -> str:
        """Take a screenshot and describe it via Gemini Vision."""
        try:
            import pyautogui
            from google import genai
            from google.genai import types

            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                return "GEMINI_API_KEY not set."

            screen = pyautogui.screenshot()
            buf = io.BytesIO()
            screen.save(buf, "PNG")
            image_data = buf.getvalue()

            client = genai.Client(api_key=api_key)
            response = client.models.generate_content(
                model=GEMINI_VISION_MODEL,
                contents=[
                    types.Part.from_bytes(data=image_data, mime_type="image/png"),
                    question,
                ],
                config=types.GenerateContentConfig(
                    max_output_tokens=500,
                    temperature=0.4,
                ),
            )
            return (response.text or "").strip() or "Could not describe the screen."
        except Exception as e:
            logger.error("screenshot_and_describe error: %s", e)
            return f"Screenshot description failed: {e}"
