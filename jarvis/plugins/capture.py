"""
jarvis/plugins/capture.py - Webcam photos, audio recording, screen recording, color picker.

Tools: webcam_photo, record_audio, screen_record, color_picker
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.capture")


def _desktop() -> Path:
    return Path.home() / "Desktop"


def _resolve(filename: str, directory: str) -> Path:
    base = Path(directory).expanduser() if directory else _desktop()
    base.mkdir(parents=True, exist_ok=True)
    return base / filename


def _open(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))
    except Exception:
        pass


class CapturePlugin(Plugin):
    name = "capture"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "webcam_photo",
                "description": "Take a photo using the webcam and save it as a JPG. Opens the photo after saving.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "default": "webcam.jpg"},
                        "directory": {"type": "string"},
                        "camera_index": {"type": "integer", "default": 0},
                    },
                },
            },
            {
                "name": "record_audio",
                "description": "Record audio from the microphone for a set duration and save as WAV. Max 120 seconds.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "duration_seconds": {
                            "type": "integer",
                            "description": "Recording duration (max 120)",
                            "default": 10,
                        },
                        "filename": {"type": "string", "default": "recording.wav"},
                        "directory": {"type": "string"},
                    },
                },
            },
            {
                "name": "screen_record",
                "description": "Record the screen for a set duration and save as a GIF. Max 30 seconds.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "duration_seconds": {
                            "type": "integer",
                            "description": "Recording duration in seconds (max 30)",
                            "default": 10,
                        },
                        "fps": {"type": "integer", "description": "Frames per second (1-5, default 2)", "default": 2},
                        "filename": {"type": "string", "default": "screen.gif"},
                        "directory": {"type": "string"},
                    },
                },
            },
            {
                "name": "color_picker",
                "description": (
                    "Get the color at a screen coordinate (or current mouse position). "
                    "Returns hex, RGB, and HSL. Use wait_seconds to give yourself time to hover over a target."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "x": {"type": "integer"},
                        "y": {"type": "integer"},
                        "wait_seconds": {
                            "type": "integer",
                            "description": "Seconds to wait before sampling (default 0)",
                            "default": 0,
                        },
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "webcam_photo":
                return self._webcam_photo(args)
            case "record_audio":
                return self._record_audio(args)
            case "screen_record":
                return self._screen_record(args)
            case "color_picker":
                return self._color_picker(args)
        return f"Unknown capture tool: {tool_name}"

    def _webcam_photo(self, args: dict) -> str:
        try:
            import cv2
        except ImportError:
            return "opencv-python not installed. Run: pip install opencv-python"

        filename = args.get("filename", "webcam.jpg")
        if not any(filename.endswith(ext) for ext in (".jpg", ".jpeg", ".png")):
            filename += ".jpg"
        out = _resolve(filename, args.get("directory", ""))
        cam_idx = int(args.get("camera_index", 0))

        cap = cv2.VideoCapture(cam_idx)
        if not cap.isOpened():
            return f"Could not open camera {cam_idx}."
        try:
            time.sleep(0.6)
            ret, frame = cap.read()
            if not ret:
                return "Failed to capture frame from camera."
            cv2.imwrite(str(out), frame)
            _open(out)
            return f"Photo saved: {out}"
        finally:
            cap.release()

    def _record_audio(self, args: dict) -> str:
        try:
            import sounddevice as sd
            import scipy.io.wavfile as wav
        except ImportError:
            return "sounddevice/scipy not installed. Run: pip install sounddevice scipy"

        duration = min(int(args.get("duration_seconds", 10)), 120)
        filename = args.get("filename", "recording.wav")
        if not filename.endswith(".wav"):
            filename += ".wav"
        out = _resolve(filename, args.get("directory", ""))

        try:
            sample_rate = 44100
            recording = sd.rec(int(duration * sample_rate), samplerate=sample_rate,
                               channels=1, dtype="int16")
            sd.wait()
            wav.write(str(out), sample_rate, recording)
            return f"Audio recorded ({duration}s) saved: {out}"
        except Exception as e:
            return f"Audio recording failed: {e}"

    def _screen_record(self, args: dict) -> str:
        try:
            import pyautogui
            from PIL import Image
        except ImportError:
            return "pyautogui/Pillow not installed."

        duration = min(int(args.get("duration_seconds", 10)), 30)
        fps = max(1, min(int(args.get("fps", 2)), 5))
        filename = args.get("filename", "screen.gif")
        if not filename.endswith(".gif"):
            filename += ".gif"
        out = _resolve(filename, args.get("directory", ""))

        frames = []
        interval = 1.0 / fps
        end_time = time.time() + duration
        try:
            while time.time() < end_time:
                img = pyautogui.screenshot()
                img = img.resize((img.width // 2, img.height // 2), Image.LANCZOS)
                frames.append(img.copy())
                time.sleep(interval)

            if not frames:
                return "No frames captured."
            frames[0].save(
                str(out),
                save_all=True,
                append_images=frames[1:],
                duration=int(1000 / fps),
                loop=0,
                optimize=True,
            )
            _open(out)
            return f"Screen recording saved ({duration}s, {len(frames)} frames): {out}"
        except Exception as e:
            return f"Screen recording failed: {e}"

    def _color_picker(self, args: dict) -> str:
        try:
            import pyautogui
        except ImportError:
            return "pyautogui not installed."

        wait = int(args.get("wait_seconds", 0))
        if wait > 0:
            time.sleep(wait)

        try:
            if "x" in args and "y" in args:
                x, y = int(args["x"]), int(args["y"])
            else:
                x, y = pyautogui.position()

            img = pyautogui.screenshot()
            r, g, b = img.getpixel((x, y))[:3]
            hex_color = f"#{r:02X}{g:02X}{b:02X}"

            import colorsys
            h, l, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
            hsl = f"hsl({round(h * 360)}, {round(s * 100)}%, {round(l * 100)}%)"

            return f"Color at ({x}, {y}):\n  Hex: {hex_color}\n  RGB: rgb({r}, {g}, {b})\n  HSL: {hsl}"
        except Exception as e:
            return f"Color picker failed: {e}"
