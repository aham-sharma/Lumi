"""
jarvis/core/state.py - Thread-safe shared state.
"""
from __future__ import annotations
import gc
import json
import logging
import threading
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("jarvis.state")

# Maximum characters to persist per message (security: avoid saving sensitive data)
_MAX_PERSISTED_MSG_LEN = 200


class _CacheEntry:
    def __init__(self, value: Any, ttl: int):
        self.value = value
        self.expires = time.time() + ttl


class JarvisState:
    def __init__(self):
        self._lock = threading.Lock()
        self.conversation_history: list[dict] = []
        self.current_song_title: str = ""
        self.music_thread: Optional[threading.Thread] = None
        self._stop_music = threading.Event()
        self.interrupt_event = threading.Event()
        self.whisper_ready = threading.Event()
        self._energy_history: deque[float] = deque(maxlen=20)
        self.active_timers: dict[str, threading.Timer] = {}
        self.caps: dict[str, bool] = {}
        self._cache: dict[str, _CacheEntry] = {}
        # Long-term conversation summary (for when history is truncated)
        self.memory_summary: str = ""
        self._state_path = Path.home() / ".jarvis" / "runtime_state.json"

        # ── Status tracking ──────────────────────────────────────────────
        self._status: str = "STARTING"
        self._start_time: float = time.time()

        # ── Hardware metrics ─────────────────────────────────────────────
        self._cpu_temperature: float = 0.0
        self._disk_free_mb: float = 0.0
        self._internet_available: bool = True

        # ── TTS/STT engine tracking ──────────────────────────────────────
        self.active_tts_engine: str = "unknown"
        self.active_stt_engine: str = "unknown"

        # ── Events for subsystem coordination ────────────────────────────
        self.kokoro_ready = threading.Event()
        self.response_started = threading.Event()

        # ── Music state ──────────────────────────────────────────────────
        self.music_playing: bool = False
        self.music_paused: bool = False
        self.current_track: str = ""

        # ── Interrupt coordination ───────────────────────────────────────
        self.processing_interrupt_ack: bool = False

        # ── GC tracking ──────────────────────────────────────────────────
        self._last_gc: float = time.time()

        # ── Summarization (protected by lock) ────────────────────────────
        self._summarize_pending: str = ""
        self._summarize_event = threading.Event()

        # Screen monitor
        self.latest_screenshot: Optional[Any] = None   # PIL Image
        self.latest_screenshot_time: float = 0.0
        self._screenshot_lock = threading.Lock()

        self._load_runtime()

    # ── Runtime persistence ──────────────────────────────────────────────

    def _runtime_payload(self) -> dict[str, Any]:
        # Truncate message content for security (avoid persisting sensitive data)
        truncated_history = []
        for msg in self.conversation_history[-30:]:
            entry = dict(msg)
            content = entry.get("content", "")
            if isinstance(content, str) and len(content) > _MAX_PERSISTED_MSG_LEN:
                entry["content"] = content[:_MAX_PERSISTED_MSG_LEN] + "…"
            truncated_history.append(entry)

        return {
            "conversation_history": truncated_history,
            "current_song_title": self.current_song_title,
            "memory_summary": self.memory_summary,
        }

    def _save_runtime_unlocked(self):
        """Snapshot state under caller's lock, then write to disk outside any lock."""
        payload = self._runtime_payload()
        path = self._state_path
        self._do_write(payload, path)

    def _do_write(self, payload: dict, path: Path) -> None:
        """Write JSON payload to disk — always called WITHOUT holding _lock."""
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except Exception:
            fallback = Path(tempfile.gettempdir()) / "jarvis_runtime_state.json"
            try:
                fallback.write_text(json.dumps(payload, indent=2), encoding="utf-8")
                self._state_path = fallback
            except Exception:
                pass

    def _load_runtime(self):
        if not self._state_path.exists():
            return
        try:
            payload = json.loads(self._state_path.read_text(encoding="utf-8"))
        except Exception:
            return
        history = payload.get("conversation_history", [])
        if isinstance(history, list):
            self.conversation_history = [
                item for item in history
                if isinstance(item, dict) and "role" in item and "content" in item
            ]
        self.current_song_title = str(payload.get("current_song_title", "") or "")
        self.memory_summary = str(payload.get("memory_summary", "") or "")

    # ── Conversation history ─────────────────────────────────────────────

    def add_message(self, role: str, content: str, max_history: int = 12):
        with self._lock:
            self.conversation_history.append({"role": role, "content": content})
            if len(self.conversation_history) > max_history:
                self.conversation_history = self.conversation_history[-max_history:]
            payload = self._runtime_payload()
            path = self._state_path
        self._do_write(payload, path)

    def get_history(self) -> list[dict]:
        with self._lock:
            return list(self.conversation_history)

    def clear_history(self):
        with self._lock:
            self.conversation_history.clear()
            payload = self._runtime_payload()
            path = self._state_path
        self._do_write(payload, path)

    # ── Song state ───────────────────────────────────────────────────────

    def set_song(self, title: str):
        with self._lock:
            self.current_song_title = title
            payload = self._runtime_payload()
            path = self._state_path
        self._do_write(payload, path)

    def clear_song(self):
        with self._lock:
            self.current_song_title = ""
            payload = self._runtime_payload()
            path = self._state_path
        self._do_write(payload, path)

    def get_song(self) -> str:
        with self._lock:
            return self.current_song_title

    def set_memory_summary(self, summary: str):
        with self._lock:
            self.memory_summary = summary
            payload = self._runtime_payload()
            path = self._state_path
        self._do_write(payload, path)

    # ── Music stop request ───────────────────────────────────────────────

    def request_stop(self): self._stop_music.set()
    def clear_stop(self):   self._stop_music.clear()
    def stop_requested(self) -> bool: return self._stop_music.is_set()

    # ── Energy calibration ───────────────────────────────────────────────

    def record_energy(self, value: float):
        with self._lock:
            self._energy_history.append(value)  # deque auto-evicts oldest at maxlen=20

    def avg_energy(self) -> Optional[float]:
        with self._lock:
            return sum(self._energy_history) / len(self._energy_history) \
                if self._energy_history else None

    # ── Capabilities ─────────────────────────────────────────────────────

    def set_cap(self, name: str, available: bool):
        with self._lock:
            self.caps[name] = available

    def has(self, name: str) -> bool:
        with self._lock:
            return self.caps.get(name, False)

    # ── Timers ───────────────────────────────────────────────────────────

    def add_timer(self, name: str, timer: threading.Timer):
        with self._lock:
            self.active_timers[name] = timer

    def cancel_timer(self, name: str) -> bool:
        with self._lock:
            t = self.active_timers.pop(name, None)
            if t:
                t.cancel()
                return True
            return False

    def list_timers(self) -> list[str]:
        with self._lock:
            return list(self.active_timers.keys())

    # ── Cache ────────────────────────────────────────────────────────────

    def cache_get(self, key: str) -> Optional[Any]:
        with self._lock:
            entry = self._cache.get(key)
            if entry and time.time() < entry.expires:
                return entry.value
            self._cache.pop(key, None)
            return None

    _MAX_CACHE_SIZE = 100

    def cache_set(self, key: str, value: Any, ttl: int):
        with self._lock:
            self._cache[key] = _CacheEntry(value, ttl)
            if len(self._cache) > self._MAX_CACHE_SIZE:
                # Evict the oldest-expiring entry
                oldest = min(self._cache, key=lambda k: self._cache[k].expires)
                del self._cache[oldest]

    # ── Status tracking ──────────────────────────────────────────────────

    def set_status(self, status: str):
        """Set the current runtime status (e.g., IDLE, LISTENING, PROCESSING)."""
        with self._lock:
            self._status = status

    def get_status(self) -> str:
        """Get the current runtime status."""
        with self._lock:
            return self._status

    def get_uptime_seconds(self) -> float:
        """Return seconds since startup."""
        return time.time() - self._start_time

    # ── Hardware metrics ─────────────────────────────────────────────────

    def set_cpu_temperature(self, temp_c: float):
        with self._lock:
            self._cpu_temperature = temp_c

    def get_cpu_temperature(self) -> float:
        with self._lock:
            return self._cpu_temperature

    def set_disk_free_mb(self, mb: float):
        with self._lock:
            self._disk_free_mb = mb

    def get_disk_free_mb(self) -> float:
        with self._lock:
            return self._disk_free_mb

    def set_internet_available(self, available: bool):
        with self._lock:
            self._internet_available = available

    def is_internet_available(self) -> bool:
        with self._lock:
            return self._internet_available

    # ── Summarization (thread-safe) ──────────────────────────────────────

    def set_summarize_pending(self, text: str):
        """Queue text for background summarization (thread-safe)."""
        with self._lock:
            self._summarize_pending = text
        self._summarize_event.set()

    def get_summarize_pending(self) -> str:
        """Read and clear the pending summarization text (thread-safe)."""
        with self._lock:
            text = self._summarize_pending
            self._summarize_pending = ""
            return text

    # ── Garbage collection ───────────────────────────────────────────────

    def maybe_collect_garbage(self, gc_every_seconds: int = 300) -> bool:
        """Run GC if enough time has passed. Returns True if GC ran."""
        now = time.time()
        with self._lock:
            if now - self._last_gc < gc_every_seconds:
                return False
            self._last_gc = now
        collected = gc.collect()
        if collected > 0:
            logger.debug("GC collected %d objects", collected)
        return True

    def set_latest_screenshot(self, img: Any) -> None:
        """Store a fresh screenshot from the background monitor thread."""
        with self._screenshot_lock:
            self.latest_screenshot = img
            self.latest_screenshot_time = time.time()

    def get_screenshot_base64(self) -> Optional[str]:
        """Return the latest screenshot as a base64-encoded PNG string.

        Returns None if no screenshot exists or it is older than 10 seconds.
        Thread-safe: copies under lock, encodes outside.
        """
        import io, base64
        with self._screenshot_lock:
            if self.latest_screenshot is None:
                return None
            if time.time() - self.latest_screenshot_time > 10.0:
                return None
            img = self.latest_screenshot.copy()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode()


state = JarvisState()
