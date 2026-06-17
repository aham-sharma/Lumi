"""
jarvis/plugins/audio_recorder.py - Record mic audio to a WAV file on demand.

Uses sounddevice + soundfile (both already in requirements).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.audio_rec")

_recording = False
_stop_event = threading.Event()
_record_thread: threading.Thread | None = None
_last_output_path = ""
_recorded_frames: list = []
_sample_rate = 44100


class AudioRecorderPlugin(Plugin):
    name = "audio_recorder"

    def startup(self) -> None:
        try:
            import sounddevice  # noqa: F401
            import soundfile    # noqa: F401
            logger.info("Audio recorder ready (sounddevice + soundfile).")
        except ImportError as e:
            logger.warning("Audio recorder deps missing: %s — run: pip install sounddevice soundfile", e)

    def shutdown(self) -> None:
        global _recording
        if _recording:
            _stop_event.set()

    def tools(self) -> list[dict]:
        return [
            {
                "name": "start_audio_recording",
                "description": (
                    "Start recording from the microphone to a WAV file. "
                    "Recording runs in the background — call stop_audio_recording when done."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "output": {
                            "type": "string",
                            "description": "Output WAV file path (default: Desktop/recording_<timestamp>.wav)",
                        },
                        "sample_rate": {
                            "type": "integer",
                            "description": "Sample rate in Hz (default: 44100)",
                            "default": 44100,
                        },
                    },
                },
            },
            {
                "name": "stop_audio_recording",
                "description": "Stop microphone recording and save the WAV file.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "audio_recording_status",
                "description": "Check if audio recording is currently active.",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "play_audio_file",
                "description": "Play back a WAV or audio file through the speakers.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the audio file to play"},
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "start_audio_recording":
                return self._start(args.get("output"), int(args.get("sample_rate", 44100)))
            case "stop_audio_recording":
                return self._stop()
            case "audio_recording_status":
                return self._status()
            case "play_audio_file":
                return self._play(args["path"])
            case _:
                return f"Unknown audio_recorder tool: {tool_name}"

    def _start(self, output: str | None, sample_rate: int) -> str:
        global _recording, _stop_event, _record_thread, _last_output_path, _recorded_frames, _sample_rate

        if _recording:
            return f"Already recording to: {_last_output_path}"

        try:
            import sounddevice as sd
            import numpy as np
        except ImportError:
            return "sounddevice not installed. Run: pip install sounddevice"

        if not output:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            ts = time.strftime("%Y%m%d_%H%M%S")
            output = os.path.join(desktop, f"recording_{ts}.wav")

        _last_output_path = output
        _sample_rate = sample_rate
        _recorded_frames = []
        _stop_event.clear()
        _recording = True

        def _record():
            global _recording
            try:
                import sounddevice as sd
                import numpy as np
                with sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32") as stream:
                    while not _stop_event.is_set():
                        data, _ = stream.read(1024)
                        _recorded_frames.append(data.copy())
            except Exception as e:
                logger.error("Audio recording error: %s", e)
            finally:
                _recording = False

        _record_thread = threading.Thread(target=_record, daemon=True, name="audio-recorder")
        _record_thread.start()
        return f"Audio recording started → {output}"

    def _stop(self) -> str:
        global _recording

        if not _recording:
            return "No recording in progress."

        _stop_event.set()
        if _record_thread:
            _record_thread.join(timeout=5)

        try:
            import numpy as np
            import soundfile as sf

            if not _recorded_frames:
                return "Recording stopped but no audio was captured."

            audio = np.concatenate(_recorded_frames, axis=0)
            sf.write(_last_output_path, audio, _sample_rate)
            duration = len(audio) / _sample_rate
            return f"Recording saved ({duration:.1f}s) → {_last_output_path}"
        except Exception as e:
            return f"Failed to save recording: {e}"

    def _status(self) -> str:
        if _recording:
            return f"Recording in progress → {_last_output_path}"
        return "Not recording."

    def _play(self, path: str) -> str:
        if not os.path.exists(path):
            return f"File not found: {path}"
        try:
            import sounddevice as sd
            import soundfile as sf

            data, sample_rate = sf.read(path, dtype="float32")
            sd.play(data, sample_rate)
            sd.wait()
            return f"Played: {path}"
        except ImportError:
            # Fallback: use pygame if sounddevice unavailable
            try:
                import pygame
                pygame.mixer.music.load(path)
                pygame.mixer.music.play()
                return f"Playing: {path}"
            except Exception as e2:
                return f"Playback failed: {e2}"
        except Exception as e:
            return f"Playback failed: {e}"
