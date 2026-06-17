"""
jarvis/plugins/music.py - Music via yt-dlp + pygame with song queue.
"""
from __future__ import annotations

import glob
import logging
import os
import tempfile
import threading
from collections import deque
from typing import Any

from ..core.config import cfg
from ..core.plugin import Plugin
from ..core.state import state

logger = logging.getLogger("jarvis.music")

_pygame = None
_use_ytdlp = False
_queue: deque[str] = deque()
_queue_lock = threading.Lock()

try:
    import pygame as _pg
    _pygame = _pg
    state.set_cap("pygame", True)
except ImportError:
    pass

try:
    import yt_dlp
    _use_ytdlp = True
    state.set_cap("ytdlp", True)
    logger.info("yt-dlp ready.")
except ImportError:
    logger.warning("yt-dlp not installed. pip install yt-dlp")
    state.set_cap("ytdlp", False)

VOLUME_STEP = cfg.get("music", "volume_step", default=0.1)


class MusicPlugin(Plugin):
    name = "music"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "play_music",
                "description": "Search and play a song, artist, or genre via YouTube. Use when user says play, put on some music, I want to hear, etc.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Song title, artist, or genre"},
                        "queue": {"type": "boolean", "description": "Add to queue instead of playing now", "default": False},
                    },
                    "required": ["query"],
                },
            },
            {
                "name": "stop_music",
                "description": "Stop music and clear the queue.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "pause_music",
                "description": "Pause the current song.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "resume_music",
                "description": "Resume paused music.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "volume_music",
                "description": "Turn music volume up or down.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "direction": {"type": "string", "enum": ["up", "down"]},
                        "amount": {"type": "number", "default": 0.1},
                    },
                    "required": ["direction"],
                },
            },
            {
                "name": "now_playing",
                "description": "What song is currently playing?",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "show_queue",
                "description": "Show songs waiting in the music queue.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "play_music":
                return self._play(args.get("query", "popular music"), args.get("queue", False))
            case "stop_music":
                return self._stop()
            case "pause_music":
                return self._pause()
            case "resume_music":
                return self._resume()
            case "volume_music":
                return self._volume(args.get("direction", "up"), args.get("amount", VOLUME_STEP))
            case "now_playing":
                return self._now_playing()
            case "show_queue":
                return self._show_queue()
        return "Unknown music command."

    def _play(self, query: str, add_to_queue: bool = False) -> str:
        if not _use_ytdlp:
            return "yt-dlp is not installed. Run pip install yt-dlp in your terminal."
        if not _pygame:
            return "pygame is not installed. Run pip install pygame in your terminal."
        if add_to_queue:
            with _queue_lock:
                _queue.append(query)
            return f"Added {query} to the queue."
        if state.music_thread and state.music_thread.is_alive():
            self._stop()
            state.music_thread.join(timeout=5)
        t = threading.Thread(
            target=self._fetch_and_play, args=(query,),
            daemon=True, name="music-player",
        )
        state.music_thread = t
        t.start()
        return f"Finding {query} for you. One moment."

    def _fetch_and_play(self, query: str):
        self._cleanup()
        state.clear_stop()
        try:
            import uuid
            # Use a unique name per download so pygame never holds a lock on
            # the file we're trying to write (WinError 32 race condition).
            tmp_base = os.path.join(tempfile.gettempdir(), f"jarvis_music_{uuid.uuid4().hex[:8]}")
            ydl_opts = {
                "format": cfg.get("music", "default_quality", default="bestaudio/best"),
                "quiet": True, "noplaylist": True, "no_warnings": True,
                "outtmpl": tmp_base,
                "postprocessors": [{
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }],
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info  = ydl.extract_info(f"ytsearch1:{query}", download=True)
                entry = info["entries"][0]
                title = entry.get("title", query)

            candidates = sorted(glob.glob(tmp_base + "*.mp3"))
            if not candidates:
                raise FileNotFoundError("Downloaded mp3 not found.")

            if state.stop_requested():
                self._cleanup()
                return

            state.set_song(title)
            _pygame.mixer.music.stop()
            _pygame.mixer.music.load(candidates[0])
            _pygame.mixer.music.play()

            from ..core.tts import speak
            speak(f"Now playing {title}.")

            while _pygame.mixer.music.get_busy():
                _pygame.time.wait(500)
                if state.stop_requested():
                    break

            state.clear_song()
            with _queue_lock:
                next_query = _queue.popleft() if _queue else None
            if next_query and not state.stop_requested():
                self._fetch_and_play(next_query)

        except Exception as e:
            logger.exception("Music fetch/play failed.")
            from ..core.tts import speak
            speak(f"Sorry, I could not play that track. {e}")
            state.clear_song()

    def _stop(self) -> str:
        state.request_stop()
        with _queue_lock:
            _queue.clear()
        try:
            if _pygame:
                _pygame.mixer.music.stop()
            state.clear_song()
            self._cleanup()
            return "Music stopped."
        except Exception as e:
            return f"Could not stop music: {e}"

    def _pause(self) -> str:
        if _pygame and _pygame.mixer.music.get_busy():
            _pygame.mixer.music.pause()
            return "Music paused."
        return "Nothing is playing right now."

    def _resume(self) -> str:
        if _pygame:
            _pygame.mixer.music.unpause()
            return "Resuming."
        return "pygame not available."

    def _volume(self, direction: str, amount: float) -> str:
        if not _pygame:
            return "pygame not available."
        current = _pygame.mixer.music.get_volume()
        new_vol = min(1.0, current + amount) if direction == "up" else max(0.0, current - amount)
        _pygame.mixer.music.set_volume(new_vol)
        return f"Volume {direction} to {int(new_vol * 100)} percent."

    def _now_playing(self) -> str:
        title = state.get_song()
        return f"Currently playing {title}." if title else "Nothing is playing at the moment."

    def _show_queue(self) -> str:
        with _queue_lock:
            q = list(_queue)
        if not q:
            return "The queue is empty."
        return "Queue: " + ", ".join(f"{i+1}. {t}" for i, t in enumerate(q))

    @staticmethod
    def _cleanup():
        tmp_base = os.path.join(tempfile.gettempdir(), "jarvis_music")
        for f in glob.glob(tmp_base + "*"):
            try:
                os.remove(f)
            except OSError:
                pass
