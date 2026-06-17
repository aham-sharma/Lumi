"""
jarvis/core/screen_monitor.py - Background screenshot capture thread.

Captures the screen every N seconds and stores the latest PIL Image in state
so other components (AI injection, computer_use plugin) always have a fresh view.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

logger = logging.getLogger("jarvis.screen_monitor")


class ScreenMonitor:
    def __init__(self) -> None:
        from .config import cfg
        self._interval: float = float(cfg.get("screen_monitor", "interval_seconds", default=2))
        res = cfg.get("screen_monitor", "max_resolution", default=[1280, 720])
        self._max_w: int = int(res[0])
        self._max_h: int = int(res[1])
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._worker, daemon=True, name="screen-monitor"
        )
        self._thread.start()
        logger.info("ScreenMonitor started (interval=%.1fs, max_res=%dx%d)",
                    self._interval, self._max_w, self._max_h)

    def stop(self) -> None:
        self._stop.set()

    def _worker(self) -> None:
        # First capture to validate the environment
        if not self._capture_once(first=True):
            logger.error("ScreenMonitor: initial capture failed — monitor disabled.")
            return
        while not self._stop.wait(self._interval):
            self._capture_once()

    def _capture_once(self, first: bool = False) -> bool:
        try:
            import pyautogui
            from PIL import Image
            from .state import state

            img = pyautogui.screenshot()
            w, h = img.size
            if w > self._max_w or h > self._max_h:
                ratio = min(self._max_w / w, self._max_h / h)
                img = img.resize((int(w * ratio), int(h * ratio)), Image.LANCZOS)
            state.set_latest_screenshot(img)
            return True
        except Exception as exc:
            if first:
                logger.error("ScreenMonitor capture failed: %s", exc)
            else:
                logger.warning("ScreenMonitor capture failed: %s", exc)
            return False
