"""
jarvis/core/tts.py - Text-to-Speech (Kokoro local primary, Edge cloud, pyttsx3 fallback).

Engine priority:
  1. Kokoro-ONNX (local, ~100ms latency)  — pip install kokoro-onnx sounddevice
  2. Edge TTS (cloud fallback)            — pip install edge-tts
  3. pyttsx3 (offline final fallback)     — pip install pyttsx3

Features:
  - Streaming: speak() accepts a streaming_callback for real-time audio playback
  - is_speaking Event: checked by wake_word.py for mid-speech interruption
  - Sentence-splitting with immediate playback of complete sentences
  - Explicit memory cleanup after each utterance (BUG 1 fix)
  - Platform-aware (Windows/Linux/macOS)
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import platform  # FIX L-port: detect Linux/Windows for conditional behaviour
import queue
import re
import tempfile
import threading
import wave
from pathlib import Path  # FIX L1: use pathlib for all paths
from typing import Callable, Optional

import numpy as np

from .config import cfg, TTS_SILENCE_PAD_MS, TTS_MAX_CHARS, DND_START_HOUR, DND_END_HOUR, TIMEZONE
from .session import voice_session
from .state import state

logger = logging.getLogger("jarvis.tts")

# FIX L-port: platform detection once at module load
_IS_LINUX = platform.system() == "Linux"
_IS_WINDOWS = platform.system() == "Windows"

_pygame: Any = None
_kokoro_pipeline: Any = None
_pyttsx3_engine: Any = None

# ── Speaking state ─────────────────────────────────────────────────────────────
is_speaking = threading.Event()

_speech_channel: any = None
_speech_lock = threading.Lock()
_speak_serial_lock = threading.Lock()


# ── Interruption state ─────────────────────────────────────────────────────────
def is_interrupted() -> bool:
    return state.interrupt_event.is_set() or voice_session.snapshot().wake_interrupted


def set_interrupted():
    state.interrupt_event.set()
    voice_session.mark_interrupted()


def clear_interrupted():
    state.interrupt_event.clear()
    voice_session.consume_interruption()


def consume_interrupted() -> bool:
    interrupted = is_interrupted()
    clear_interrupted()
    return interrupted


# ── pygame ────────────────────────────────────────────────────────────────────
try:
    import pygame as _pg
    _pygame = _pg
    _pygame.mixer.pre_init(frequency=44100, size=-16, channels=2, buffer=512)
    _pygame.mixer.init()
    _pygame.mixer.set_num_channels(8)
    state.set_cap("pygame", True)
    logger.info("pygame mixer ready.")
except Exception as e:
    logger.warning("pygame unavailable: %s", e)
    state.set_cap("pygame", False)

# ── Kokoro (local neural TTS) ──────────────────────────────────────────────────
_KOKORO_LOADED = False
_kokoro_fail_count = 0
_KOKORO_MAX_FAILS = 3
# FIX P-thermal: thermal kill switch — set by thermal monitor to force-disable Kokoro
_kokoro_thermal_disabled = False

try:
    from kokoro_onnx import Kokoro

    _KOKORO_MODEL = cfg.get("tts", "kokoro_model", default="kokoro-v1.0.onnx")
    _KOKORO_VOICE = cfg.get("tts", "kokoro_voice", default="af_bella")

    def _try_load_kokoro() -> bool:
        global _kokoro_pipeline
        try:
            # FIX L1: use pathlib for all path resolution
            model_path = cfg.get("tts", "kokoro_model_path", default="").strip()
            voices_path = cfg.get("tts", "kokoro_voices_path", default="").strip()
            if model_path and voices_path and Path(model_path).exists() and Path(voices_path).exists():
                _kokoro_pipeline = Kokoro(model_path=model_path, voices_path=voices_path)
            else:
                pkg_root = Path(__file__).resolve().parent.parent.parent  # FIX L1: pathlib
                model_default = pkg_root / "kokoro" / _KOKORO_MODEL
                voices_default = pkg_root / "kokoro" / "voices-v1.0.bin"
                if model_default.exists() and voices_default.exists():
                    _kokoro_pipeline = Kokoro(model_path=str(model_default), voices_path=str(voices_default))
                else:
                    logger.warning(
                        "Kokoro model/voices files not found. "
                        "Download from: https://github.com/thewh1teagle/kokoro-onnx/releases "
                        "Place in ./kokoro/ directory next to jarvis/, or set "
                        "tts.kokoro_model_path and tts.kokoro_voices_path in config.yaml"
                    )
                    return False

            state.set_cap("kokoro_tts", True)
            logger.info("Kokoro TTS ready (model=%s, voice=%s, local, ~100ms).", _KOKORO_MODEL, _KOKORO_VOICE)
            return True
        except Exception as e:
            logger.warning("Kokoro init failed: %s", e)
            state.set_cap("kokoro_tts", False)
            return False

    _KOKORO_LOADED = _try_load_kokoro()
except ImportError:
    logger.warning("kokoro-onnx not installed. Install: pip install kokoro-onnx sounddevice")
    state.set_cap("kokoro_tts", False)


# FIX P-thermal: public helpers so thermal monitor can disable/enable Kokoro
def set_kokoro_thermal_disabled(disabled: bool) -> None:
    """Called by thermal monitor. Forces Edge TTS fallback when True."""
    global _kokoro_thermal_disabled
    if _kokoro_thermal_disabled != disabled:
        logger.warning("Kokoro thermal kill switch: %s", "DISABLED" if disabled else "RE-ENABLED")
    _kokoro_thermal_disabled = disabled


def _kokoro_available() -> bool:
    """Single source of truth for whether to use Kokoro right now."""
    return _KOKORO_LOADED and _kokoro_pipeline is not None and not _kokoro_thermal_disabled


# ── Edge TTS (cloud fallback — ALWAYS loaded) ─────────────────────────────────
_EDGE_TTS_LOADED = False
try:
    import edge_tts
    _EDGE_TTS_LOADED = True
    state.set_cap("edge_tts", True)
    logger.info("Edge TTS ready (cloud, fallback).")
except ImportError:
    logger.warning("edge-tts not installed. Install: pip install edge-tts")
    state.set_cap("edge_tts", False)

# ── pyttsx3 (final offline fallback) ──────────────────────────────────────────
try:
    import pyttsx3 as _p3
    _pyttsx3_engine = _p3.init()
    rate = cfg.get("tts", "pyttsx3_rate", default=170)
    _pyttsx3_engine.setProperty("rate", rate)
    voices = _pyttsx3_engine.getProperty("voices")
    if voices:
        _pyttsx3_engine.setProperty("voice", voices[0].id)
    state.set_cap("pyttsx3", True)
    logger.info("pyttsx3 ready (offline fallback).")
except Exception as e:
    logger.warning("pyttsx3 unavailable: %s", e)
    state.set_cap("pyttsx3", False)

# ── TTS cooldown tracking ────────────────────────────────────────────────────
import time as _time
_POST_TTS_COOLDOWN_S = 0.6   # 600ms covers PAM8403 reverb tail
_last_speak_end: float = 0.0


def get_tts_cooldown_remaining() -> float:
    elapsed = _time.time() - _last_speak_end
    remaining = _POST_TTS_COOLDOWN_S - elapsed
    return max(0.0, remaining)


# ── Music helpers ──────────────────────────────────────────────────────────────
def pause_music() -> bool:
    if _pygame:
        try:
            if _pygame.mixer.music.get_busy():
                _pygame.mixer.music.pause()
                return True
        except Exception:
            pass
    return False


def unpause_music():
    if _pygame:
        try:
            _pygame.mixer.music.unpause()
        except Exception:
            pass


def stop_speaking():
    global _speech_channel
    stopped_audio = False
    with _speech_lock:
        if _pygame:
            try:
                for ch in range(0, _pygame.mixer.get_num_channels()):
                    try:
                        c = _pygame.mixer.Channel(ch)
                        if c.get_busy():
                            c.stop()
                            stopped_audio = True
                    except Exception:
                        pass
                if _speech_channel and _speech_channel.get_busy():
                    _speech_channel.stop()
                    stopped_audio = True
            except Exception as e:
                logger.debug("stop_speech error: %s", e)
        is_speaking.clear()
        voice_session.finish_speaking()
    if stopped_audio:
        logger.info("TTS interrupted by wake word")


def stop_speech():
    stop_speaking()


# ── Beep ──────────────────────────────────────────────────────────────────────
def beep(frequency: int = 880, duration_ms: int = 120, volume: float = 0.3):
    if not _pygame:
        return
    wave = None  # FIX BUG 1: track for explicit cleanup
    stereo = None
    sound = None
    try:
        rate = 44100
        samples = int(rate * duration_ms / 1000)
        t = np.linspace(0, duration_ms / 1000, samples, False)
        wave = (np.sin(2 * np.pi * frequency * t) * volume * 32767).astype(np.int16)
        stereo = np.column_stack([wave, wave])
        sound = _pygame.sndarray.make_sound(stereo)
        ch = _pygame.mixer.find_channel()
        if ch:
            ch.play(sound)
            _pygame.time.wait(duration_ms + 50)
    except Exception:
        pass
    finally:
        # FIX BUG 1: explicitly release numpy + sound objects to prevent drift
        if sound is not None:
            try:
                del sound
            except Exception:
                pass
        if stereo is not None:
            try:
                del stereo
            except Exception:
                pass
        if wave is not None:
            try:
                del wave
            except Exception:
                pass


def beep_success():
    beep(frequency=1200, duration_ms=80)
    beep(frequency=1400, duration_ms=80)


def beep_error():
    beep(frequency=220, duration_ms=300)


# ── Sentence splitter ─────────────────────────────────────────────────────────
_SENT_SPLIT = re.compile(r'(?<=[.!?])\s+')


def chunk_text(text: str) -> list[str]:
    """
    Split long text into chunks under 300 chars (BUG 4 fix — Kokoro phoneme overflow).
    """
    sentences = _SENT_SPLIT.split(text.strip())
    chunks: list[str] = []
    buf = ""

    for sent in sentences:
        sent = sent.strip()
        if not sent:
            continue
        if buf and len(buf) + len(sent) + 1 > 300:
            chunks.append(buf)
            buf = sent
        else:
            buf = (buf + " " + sent).strip() if buf else sent

    if buf:
        chunks.append(buf)

    return chunks if chunks else [text.strip()]


def _split_sentences(text: str) -> list[str]:
    """
    FIX BUG 3: Split text into speakable chunks without breaking:
      - filenames (screenshot.png)
      - decimals (3.14)
      - ellipsis (...)
      - quotes inside sentences

    Protects these patterns with placeholders, then restores them.
    """
    if not text or not text.strip():
        return []

    # FIX BUG 3: protect ellipsis first
    protected = text.replace("...", "___ELLIPSIS___")
    # FIX BUG 3: protect decimals like 3.14
    protected = re.sub(r'(\d)\.(\d)', r'\1___DOT___\2', protected)
    # FIX BUG 3: protect filenames/identifiers like screenshot.png, mymodule.func
    protected = re.sub(r'(\w)\.(\w)', r'\1___DOT___\2', protected)

    # Split only on sentence-ending punct + space + capital
    raw = re.split(r'(?<=[.!?])\s+(?=[A-Z])', protected)

    # Restore placeholders
    raw = [
        p.replace("___ELLIPSIS___", "...").replace("___DOT___", ".")
        for p in raw
    ]

    result: list[str] = []
    for chunk in raw:
        chunk = chunk.strip()
        if not chunk:
            continue
        if len(chunk) > 200:
            parts = [p.strip() for p in chunk.split(",") if p.strip()]
            buf = ""
            for p in parts:
                buf = f"{buf}, {p}" if buf else p
                if len(buf) >= 60:
                    result.append(buf)
                    buf = ""
            if buf:
                result.append(buf)
        else:
            result.append(chunk)
    return result or [text.strip()]


# ── Kokoro audio generation ──────────────────────────────────────────────────
def _generate_kokoro_audio(text: str, voice: str) -> Optional[bytes]:
    """Generate audio via Kokoro-ONNX. Returns WAV bytes or None on failure."""
    if not _kokoro_pipeline:
        return None
    samples = None  # FIX BUG 1: explicit cleanup tracking
    buf = None
    try:
        import io as _io
        import soundfile as _sf

        samples, sample_rate = _kokoro_pipeline.create(
            text,
            voice=voice,
            speed=1.0,
        )

        buf = _io.BytesIO()
        _sf.write(buf, samples, sample_rate, format="WAV")
        wav_bytes = buf.getvalue()

        # FIX BUG 1: explicitly free numpy + BytesIO — ~35MB accumulates without this
        del samples
        samples = None
        buf.close()
        del buf
        buf = None

        return wav_bytes
    except Exception as e:
        logger.warning("Kokoro generation failed for '%s': %s", text[:40], e)
        return None
    finally:
        # FIX BUG 1: defensive cleanup on exception path too
        if samples is not None:
            try:
                del samples
            except Exception:
                pass
        if buf is not None:
            try:
                buf.close()
            except Exception:
                pass


# ── Pygame audio player ───────────────────────────────────────────────────────
_clock = None


def _pad_wav_silence(data: bytes, pad_ms: int) -> bytes:
    """Prepend and append silence to a WAV buffer to prevent PAM8403 amp pop."""
    if pad_ms <= 0 or data[:4] != b"RIFF":
        return data
    try:
        with io.BytesIO(data) as src:
            with wave.open(src, "rb") as wf:
                sample_rate = wf.getframerate()
                channels = wf.getnchannels()
                sample_width = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
        pad_frames = int(sample_rate * pad_ms / 1000)
        silence = b"\x00" * (pad_frames * channels * sample_width)
        padded_frames = silence + frames + silence
        out = io.BytesIO()
        with wave.open(out, "wb") as wf_out:
            wf_out.setnchannels(channels)
            wf_out.setsampwidth(sample_width)
            wf_out.setframerate(sample_rate)
            wf_out.writeframes(padded_frames)
        return out.getvalue()
    except Exception:
        return data


def _play_audio_bytes(data: bytes, channel=None):
    """Play raw audio bytes via pygame. Returns the channel used."""
    global _clock, _speech_channel
    tmp_path: Optional[Path] = None  # FIX L1: pathlib
    sound = None
    try:
        suffix = ".wav" if data[:4] == b"RIFF" else ".mp3"
        if suffix == ".wav":
            data = _pad_wav_silence(data, TTS_SILENCE_PAD_MS)
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)  # FIX L1: pathlib

        sound = _pygame.mixer.Sound(str(tmp_path))
        if channel is None:
            channel = _pygame.mixer.find_channel(True)

        with _speech_lock:
            _speech_channel = channel

        channel.play(sound)

        if _clock is None:
            _clock = _pygame.time.Clock()
        while channel.get_busy():
            if not is_speaking.is_set():
                channel.stop()
                break
            _clock.tick(20)

    except Exception as e:
        logger.error("Pygame playback error: %s", e)
    finally:
        # FIX BUG 1: explicit Sound release + temp-file delete
        if sound is not None:
            try:
                del sound
            except Exception:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


# ── Kokoro pipelined speaker ─────────────────────────────────────────────────
def _speak_kokoro_pipelined(sentences: list[str]):
    """Generate + play via Kokoro with a producer thread pipeline."""
    global _kokoro_fail_count, _KOKORO_LOADED
    voice = _KOKORO_VOICE

    _DONE = object()
    audio_q: queue.Queue = queue.Queue(maxsize=2)
    had_failure = False

    def producer():
        nonlocal had_failure
        for sentence in sentences:
            audio = _generate_kokoro_audio(sentence, voice)
            if audio is None:
                had_failure = True
            audio_q.put(audio)
        audio_q.put(_DONE)

    t = threading.Thread(target=producer, daemon=True, name="kokoro-producer")
    t.start()

    while True:
        item = audio_q.get()
        if item is _DONE:
            break
        if item is None:
            continue
        _play_audio_bytes(item)
        # FIX BUG 1: release the WAV byte buffer from the queue explicitly
        del item

    t.join(timeout=5)

    # FIX P2: circuit breaker — disable Kokoro for session after N failures
    if had_failure:
        _kokoro_fail_count += 1
        if _kokoro_fail_count >= _KOKORO_MAX_FAILS:
            _KOKORO_LOADED = False
            logger.warning(
                "Kokoro disabled after %d consecutive failures — "
                "falling back to Edge TTS for the rest of this session.",
                _kokoro_fail_count,
            )
    else:
        _kokoro_fail_count = 0


# ── pyttsx3 ───────────────────────────────────────────────────────────────────
def _speak_pyttsx3(text: str):
    if not _pyttsx3_engine:
        print(f"[TTS unavailable] {text}")
        return
    try:
        _pyttsx3_engine.say(text)
        _pyttsx3_engine.runAndWait()
    except Exception as e:
        logger.error("pyttsx3 error: %s", e)


# ── Edge TTS ─────────────────────────────────────────────────────────────────
async def _speak_edge_async(text: str, voice: str):
    import edge_tts

    comm = edge_tts.Communicate(text, voice=voice)
    audio_data = b""
    async for chunk in comm.stream():
        if chunk["type"] == "audio":
            audio_data += chunk["data"]
    return audio_data


def _speak_edge(text: str):
    """Speak text via Edge TTS using pygame for playback."""
    if not _pygame:
        print(f"[TTS unavailable] {text}")
        return
    audio_data = None  # FIX BUG 1: explicit cleanup
    try:
        voice = cfg.get("tts", "edge_voice", default="en-GB-RyanNeural")
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            # Called from within an async context (e.g. uvicorn) — run in a fresh loop on a new thread
            import concurrent.futures
            def _run_in_new_loop():
                new_loop = asyncio.new_event_loop()
                try:
                    return new_loop.run_until_complete(_speak_edge_async(text, voice))
                finally:
                    new_loop.close()
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                audio_data = ex.submit(_run_in_new_loop).result(timeout=15)
        else:
            audio_data = asyncio.run(_speak_edge_async(text, voice))
        if audio_data:
            _play_audio_bytes(audio_data)
    # FIX P3: specific network error handling with pyttsx3 fallback
    except (ConnectionError, TimeoutError, OSError) as e:
        logger.warning("Edge TTS network error: %s — falling back to pyttsx3", e)
        try:
            state.set_internet_available(False)
        except Exception:
            pass
        _speak_pyttsx3(text)
    except Exception as e:
        logger.error("Edge TTS error: %s", e)
        _speak_pyttsx3(text)
    finally:
        # FIX BUG 1: free the Edge audio bytes explicitly
        if audio_data is not None:
            try:
                del audio_data
            except Exception:
                pass


# ── TTS text sanitizer ────────────────────────────────────────────────────────
_URL_RE = re.compile(r'https?://\S+|www\.\S+')
_CODE_BLOCK_RE = re.compile(r'```[\w]*.*?```', re.DOTALL)
_INLINE_CODE_RE = re.compile(r'`[^`]+`')
_HEADER_STRIP_RE = re.compile(r'^#{1,6}\s+', re.MULTILINE)
_MARKDOWN_BOLD_RE = re.compile(r'\*\*([^*]+)\*\*|\*([^*]+)\*|__([^_]+)__|_([^_]+)_')


def sanitize_for_tts(text: str) -> str:
    """Strip markdown/URLs, truncate to TTS_MAX_CHARS (3 sentences + 'and more')."""
    if not text:
        return text
    text = _CODE_BLOCK_RE.sub(" some code ", text)
    text = _INLINE_CODE_RE.sub(" some code ", text)
    text = _URL_RE.sub(" a link ", text)
    text = _HEADER_STRIP_RE.sub("", text)
    text = _MARKDOWN_BOLD_RE.sub(r'\1\2\3\4', text)
    text = text.replace("**", "").replace("*", "").replace("`", "").replace("#", "")
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) > TTS_MAX_CHARS:
        sentences = re.split(r'(?<=[.!?])\s+', text)
        truncated = " ".join(sentences[:3]).strip()
        if len(truncated) < len(text):
            text = truncated + ", and more."
        else:
            text = text[:TTS_MAX_CHARS].rsplit(' ', 1)[0] + "... and more."
    return text


def _is_dnd() -> bool:
    """Return True if current local time falls in Do Not Disturb window."""
    try:
        from datetime import datetime
        try:
            from zoneinfo import ZoneInfo
            now_hour = datetime.now(ZoneInfo(TIMEZONE)).hour
        except Exception:
            now_hour = datetime.now().hour
        if DND_START_HOUR > DND_END_HOUR:
            return now_hour >= DND_START_HOUR or now_hour < DND_END_HOUR
        return DND_START_HOUR <= now_hour < DND_END_HOUR
    except Exception:
        return False


# ── Public speak() ───────────────────────────────────────────────────────────
def _speak_impl(text: str, streaming_callback: Callable[[str], None] | None = None):
    """Speak text aloud."""
    global _last_speak_end
    text = sanitize_for_tts(text)
    if not text:
        return
    try:
        print(f"\nJarvis: {text}\n")
    except UnicodeEncodeError:
        print(f"\nJarvis: {text.encode('ascii', errors='replace').decode()}\n")
    # DND: 23:00–07:00 → LEDs off, volume 40%
    if _is_dnd():
        if _IS_LINUX:
            try:
                import subprocess as _sp
                dnd_vol = cfg.get("dnd", "volume_pct", default=40)
                _sp.run(["amixer", "sset", "PCM", f"{dnd_vol}%"], capture_output=True)
            except Exception:
                pass
        try:
            from .led import set_mode, LedMode
            set_mode(LedMode.OFF)
        except Exception:
            pass
    was_playing = pause_music()
    is_speaking.set()
    voice_session.begin_speaking()
    try:
        if len(text) > 300:
            chunks = chunk_text(text)
        else:
            chunks = _split_sentences(text)

        # FIX P-thermal: route through _kokoro_available() so thermal monitor can force Edge
        if _kokoro_available() and _pygame:
            state.active_tts_engine = "kokoro"
            if streaming_callback:
                _stream_sentences_kokoro(chunks, streaming_callback)
            else:
                try:
                    _speak_kokoro_pipelined(chunks)
                except Exception as e:
                    logger.warning("Kokoro failed: %s — falling back to Edge TTS", e)
                    for chunk in chunks:
                        _speak_edge(chunk)
        elif _EDGE_TTS_LOADED and _pygame:
            state.active_tts_engine = "edge"
            if streaming_callback:
                for chunk in chunks:
                    streaming_callback(chunk)
                    _speak_edge(chunk)
            else:
                for chunk in chunks:
                    _speak_edge(chunk)
        else:
            state.active_tts_engine = "pyttsx3"
            for chunk in chunks:
                _speak_pyttsx3(chunk)
    finally:
        is_speaking.clear()
        voice_session.finish_speaking()
        _last_speak_end = _time.time()
        if was_playing:
            unpause_music()


def speak(text: str, streaming_callback: Callable[[str], None] | None = None):
    """Serialize all speech so background threads cannot talk over each other."""
    with _speak_serial_lock:
        if is_interrupted():
            logger.debug("Skipping speech because a wake-word interruption is pending.")
            return
        _speak_impl(text, streaming_callback)


def _stream_sentences_kokoro(sentences: list[str], callback: Callable[[str], None]):
    """Speak sentences via Kokoro, calling callback for each complete sentence."""
    voice = _KOKORO_VOICE

    _DONE = object()
    audio_q: queue.Queue = queue.Queue(maxsize=2)

    def producer():
        for sentence in sentences:
            audio = _generate_kokoro_audio(sentence, voice)
            audio_q.put((sentence, audio))
        audio_q.put((None, _DONE))

    t = threading.Thread(target=producer, daemon=True, name="kokoro-stream-producer")
    t.start()

    while True:
        sentence, item = audio_q.get()
        if item is _DONE:
            break
        if item is None:
            continue
        callback(sentence)
        _play_audio_bytes(item)
        # FIX BUG 1: free WAV buffer after play
        del item

    t.join(timeout=5)