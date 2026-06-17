"""
jarvis/plugins/screen_recorder.py - Record the screen to a video file.

Uses mss (fast screen capture) + opencv-python (video encoding).
Install: pip install mss opencv-python (opencv already in requirements)
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.recorder")

_recording = False
_record_thread: threading.Thread | None = None
_stop_event = threading.Event()
_last_output_path = ""


class ScreenRecorderPlugin(Plugin):
    name = "screen_recorder"

    def startup(self) -> None:
        try:
            import mss  # noqa: F401
            import cv2  # noqa: F401
            logger.info("Screen recorder ready (mss + opencv).")
        except ImportError as e:
            logger.warning("Screen recorder deps missing: %s — run: pip install mss opencv-python", e)

    def shutdown(self) -> None:
        global _recording
        if _recording:
            _stop_event.set()

    def tools(self) -> list[dict]:
        return [
            {
                "name": "start_recording",
                "description": (
                    "Start recording the screen to a video file. "
                    "Recording runs in the background — use stop_recording when done."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "output": {
                            "type": "string",
                            "description": "Output file path (default: Desktop/recording_<timestamp>.mp4)",
                        },
                        "fps": {
                            "type": "integer",
                            "description": "Frames per second (default: 15)",
                            "default": 15,
                        },
                    },
                },
            },
            {
                "name": "stop_recording",
                "description": "Stop the current screen recording and save the file.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "recording_status",
                "description": "Check if screen recording is currently active.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "start_recording":
                return self._start(args.get("output"), int(args.get("fps", 15)))
            case "stop_recording":
                return self._stop()
            case "recording_status":
                return self._status()
            case _:
                return f"Unknown screen_recorder tool: {tool_name}"

    def _start(self, output: str | None, fps: int) -> str:
        global _recording, _record_thread, _stop_event, _last_output_path

        if _recording:
            return f"Already recording to: {_last_output_path}"

        try:
            import mss
            import cv2
        except ImportError:
            return "mss or opencv not installed. Run: pip install mss opencv-python"

        if not output:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            ts = time.strftime("%Y%m%d_%H%M%S")
            output = os.path.join(desktop, f"recording_{ts}.mp4")

        _last_output_path = output
        _stop_event.clear()
        _recording = True

        def _record():
            global _recording
            try:
                with mss.mss() as sct:
                    monitor = sct.monitors[1]
                    w, h = monitor["width"], monitor["height"]
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                    out = cv2.VideoWriter(output, fourcc, fps, (w, h))
                    frame_time = 1.0 / fps
                    while not _stop_event.is_set():
                        t0 = time.time()
                        img = sct.grab(monitor)
                        frame = cv2.cvtColor(
                            __import__("numpy").array(img), cv2.COLOR_BGRA2BGR
                        )
                        out.write(frame)
                        elapsed = time.time() - t0
                        if elapsed < frame_time:
                            time.sleep(frame_time - elapsed)
                    out.release()
            except Exception as e:
                logger.error("Recording error: %s", e)
            finally:
                _recording = False

        _record_thread = threading.Thread(target=_record, daemon=True, name="screen-recorder")
        _record_thread.start()
        return f"Recording started → {output} ({fps} fps)"

    def _stop(self) -> str:
        global _recording
        if not _recording:
            return "No recording in progress."
        _stop_event.set()
        if _record_thread:
            _record_thread.join(timeout=5)
        return f"Recording stopped. Saved to: {_last_output_path}"

    def _status(self) -> str:
        if _recording:
            return f"Recording in progress → {_last_output_path}"
        return "Not recording."
