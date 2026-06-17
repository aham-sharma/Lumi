"""
jarvis/core/stt.py - Speech-to-Text via Groq Whisper Large v3 Turbo.

Why Groq:
  - whisper-large-v3-turbo runs at 216x real-time on Groq's hardware
  - A 4-second voice command comes back transcribed in ~200ms
  - Far more accurate than local whisper-tiny
  - No GPU or local model needed — just an API key
  - Free tier: 28,800 seconds of audio per day (8 hours)

Flow:
  1. Pause music
  2. Beep OUTSIDE mic context (echo never captured)
  3. 0.25s pause for beep echo to decay
  4. Open mic, wait up to listen_timeout (2s) for speech
  5. Save raw audio as 16kHz mono WAV (what Groq expects)
  6. POST to Groq API — back in ~200ms
  7. Filter hallucinations
  8. Resume music
  9. Return text or "" if nothing heard

Setup:
  pip install groq
  Add GROQ_API_KEY=... to your .env
  Get a free key at: https://console.groq.com
"""
from __future__ import annotations

import logging
import os
import random
import tempfile
import threading
import time
import wave
from collections import Counter
from typing import Any

import numpy as np
import speech_recognition as sr

from .config import cfg, NOISE_SUPPRESSION_ENABLED, WAKE_SENSITIVITY
from .state  import state

logger = logging.getLogger("jarvis.stt")

# ── Constants ──────────────────────────────────────────────────────────────────
_ENERGY_FLOOR  = cfg.get("stt", "energy_floor",     default=500)
_ENERGY_CEIL   = cfg.get("stt", "energy_ceiling",   default=4000)
_PAUSE_TH      = cfg.get("stt", "pause_threshold",  default=0.8)  # FIX: 0.8 balances speed vs phrase completeness
_PHRASE_TH     = cfg.get("stt", "phrase_threshold", default=0.3)
_NON_SPEAKING  = cfg.get("stt", "non_speaking_duration", default=0.8)
_LISTEN_TO     = cfg.get("stt", "listen_timeout",   default=4)   # BUG 6: reduced from 2 to 4
_PHRASE_LIMIT  = cfg.get("stt", "phrase_time_limit",default=8)   # BUG 6: reduced from 12 to 8
_CALIBRATION_S = cfg.get("stt", "calibration_seconds", default=2.0)
_MIC_SETTLE_S  = cfg.get("stt", "mic_settle_seconds", default=0.25)
_DYNAMIC_ENERGY_DAMPING = cfg.get("stt", "dynamic_energy_adjustment_damping", default=0.15)
_DYNAMIC_ENERGY_RATIO   = cfg.get("stt", "dynamic_energy_ratio", default=1.5)
_MAX_GROQ_RETRIES       = max(1, int(cfg.get("stt", "max_retries", default=3)))
_GROQ_RETRY_DELAY_S     = float(cfg.get("stt", "retry_delay", default=0.4))
_VAD_THRESHOLD          = float(cfg.get("stt", "vad_threshold",             default=0.5))
_VAD_POST_SPEECH_MS     = int  (cfg.get("stt", "vad_post_speech_ms",           default=400))
_RECALIBRATE_INTERVAL_S = float(cfg.get("stt", "recalibrate_interval_minutes", default=15)) * 60
_LOW_CONFIDENCE_CLARIFY = bool (cfg.get("stt", "low_confidence_clarify",       default=True))
_STREAMING_VAD_ENABLED  = bool (cfg.get("stt", "streaming_vad_enabled",        default=False))
_SAMPLE_RATE            = 16000
_SAMPLE_WIDTH           = 2

# Groq model — turbo is fastest, large-v3 is most accurate
_GROQ_MODEL    = cfg.get("stt", "groq_model", default="whisper-large-v3-turbo")
_GROQ_LANGUAGE = str(cfg.get("stt", "language", default="en") or "en").strip()
_VOCAB_PROMPT  = (
    "Jarvis, Ollama, search, play music, pause, stop, weather, WhatsApp, "
    "open browser, Google, Wikipedia, timer, reminder, volume, "
    "screenshot, email, calendar, notes"
)
_CONFIG_PROMPT = str(cfg.get("stt", "context_prompt", default="") or "").strip()
_GROQ_PROMPT   = ". ".join(part for part in (_CONFIG_PROMPT, _VOCAB_PROMPT) if part)


def _get_dynamic_prompt() -> str:
    """Build a context-aware vocab hint for Whisper based on current system state."""
    parts: list[str] = []
    if _CONFIG_PROMPT:
        parts.append(_CONFIG_PROMPT)
    try:
        if state.music_playing:
            parts.append(
                "pause music, stop music, skip song, next track, previous track, "
                "volume up, volume down, shuffle"
            )
    except Exception:
        pass
    try:
        hist = state.conversation_history
        if hist:
            last = next((m for m in reversed(hist) if m.get("role") == "assistant"), None)
            if last and last.get("content"):
                parts.append(str(last["content"])[:100])
    except Exception:
        pass
    parts.append(_VOCAB_PROMPT)
    return ". ".join(p for p in parts if p)


# Words/phrases Whisper hallucinates on silence or music
_HALLUCINATIONS = {
    "thank you", "thanks for watching", "thanks for listening",
    "thank you for watching", "please subscribe", "see you next time",
    "see you", "bye", "bye bye", "subtitles by", "transcribed by",
    "you", "like", "oh", "hmm", "um", "uh", "ah",
    "okay", "ok", "the", "a", "an", "i", "it", "so",
    "music", "applause", "[music]", "[applause]", "(music)",
    "[singing]", "(singing)", "[instrumental]", "[laughter]",
    # FIX: Expanded blocklist — common Whisper hallucinations on silence/music
    "subscribe", "like and subscribe", "hit the bell",
    "don't forget to subscribe", "share this video",
    "follow me", "leave a comment", "check out",
    "link in the description", "sponsored by",
    "thanks", "thank", "gracias", "merci", "danke",
    "silence", "...", "…",
    "you're welcome", "welcome", "hello", "hi",
    "good morning", "good night", "good evening",
    "shhh", "shh", "huh", "mhm", "mmm", "hm",
    "yeah", "yep", "nah", "nope", "right",
    # FIX Bug 4: "hi" and "high" are indistinguishable in STT
    # Block "hi" when it might be a mishearing — user's intent usually "high"
    # is captured by phrase_threshold; "hi" alone is almost always a hallucination
    "hi there", "hi jarvis", "hi there jarvis",
}

# Basic English word list — used to detect gibberish (words not in dictionary)
# Covers ~3000 most common English words. Words not in this list + not proper nouns
# are considered potential gibberish when they appear 3+ times in a transcript.
_BASIC_WORDS: set[str] = {
    "i", "me", "my", "myself", "we", "our", "ours", "ourselves", "you", "your",
    "yours", "yourself", "yourselves", "he", "him", "his", "himself", "she",
    "her", "hers", "herself", "it", "its", "itself", "they", "them", "their",
    "theirs", "themselves", "what", "which", "who", "whom", "this", "that",
    "these", "those", "am", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "having", "do", "does", "did", "doing", "a", "an",
    "the", "and", "but", "if", "or", "because", "as", "until", "while", "of",
    "at", "by", "for", "with", "about", "against", "between", "into", "through",
    "during", "before", "after", "above", "below", "to", "from", "up", "down",
    "in", "out", "on", "off", "over", "under", "again", "further", "then",
    "once", "here", "there", "when", "where", "why", "how", "all", "each",
    "few", "more", "most", "other", "some", "such", "no", "nor", "not",
    "only", "own", "same", "so", "than", "too", "very", "s", "t", "can",
    "will", "just", "don", "should", "now", "d", "ll", "m", "o", "re", "ve",
    "y", "ain", "aren", "couldn", "didn", "doesn", "hadn", "hasn", "haven",
    "isn", "ma", "mightn", "mustn", "needn", "shan", "shouldn", "wasn", "weren",
    "won", "wouldn", "jarvis", "play", "pause", "stop", "skip", "next", "previous",
    "music", "song", "songs", "weather", "time", "timer", "remind", "reminder",
    "email", "message", "call", "text", "open", "close", "shut", "start", "end",
    "turn", "set", "get", "put", "take", "make", "go", "come", "see", "look",
    "want", "need", "know", "think", "say", "tell", "ask", "try", "use", "find",
    "give", "talk", "read", "spell", "check", "send", "show", "hear", "write",
    "listen", "watch", "save", "delete", "cancel", "confirm", "yes", "no",
    "maybe", "okay", "ok", "great", "good", "bad", "stop", "wait", "hold",
    "back", "again", "quit", "exit", "help", "repeat", "undo", "change",
    "increase", "decrease", "louder", "softer", "faster", "slower", "volume",
    "brightness", "screenshot", "photo", "picture", "window", "app", "application",
    "chrome", "browser", "search", "google", "wiki", "wikipe", "youtube", "netflix",
    "spotify", "twitter", "facebook", "instagram", "slack", "discord", "teams",
    "zoom", "meet", "calendar", "schedule", "meeting", "task", "note", "notes",
    "alarm", "wake", "sleep", "shutdown", "restart", "reboot", "lock", "unlock",
    "home", "office", "room", "bedroom", "kitchen", "bathroom", "living", "desk",
    "computer", "laptop", "phone", "tablet", "tv", "television", "speaker",
    "light", "lights", "lamp", "thermostat", "temperature", "heat", "cool",
    "ac", "air", "conditioning", "door", "window", "blinds", "curtains", "fan",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "hundred", "thousand", "million", "billion",
    "first", "second", "third", "last", "next", "previous", "current", "new",
    "old", "young", "hot", "cold", "warm", "cool", "big", "small", "large",
    "little", "huge", "tiny", "long", "short", "tall", "high", "low", "fast",
    "slow", "quick", "easy", "hard", "difficult", "simple", "complex", "free",
    "busy", "open", "closed", "on", "off", "up", "down", "left", "right",
    "straight", "around", "inside", "outside", "today", "tomorrow", "yesterday",
    "morning", "afternoon", "evening", "night", "midnight", "noon", "dawn",
    "dusk", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
    "sunday", "week", "month", "year", "day", "hour", "minute", "second",
    "today", "tonight", "weekend", "spring", "summer", "fall", "autumn", "winter",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "christmas", "halloween",
    "easter", "thanksgiving", "newyear", "valentine", "love", "like", "hate",
    "happy", "sad", "angry", "excited", "bored", "tired", "sleepy", "awake",
    "hungry", "thirsty", "sick", "well", "healthy", "fine", "okay", "ok",
    "please", "thanks", "thank", "sorry", "excuse", "pardon", "congratulation",
    "birthday", "anniversary", "party", "dinner", "lunch", "breakfast", "meal",
    "coffee", "tea", "water", "juice", "soda", "beer", "wine", "cocktail",
    "food", "pizza", "burger", "sandwich", "salad", "soup", "pasta", "rice",
    "bread", "cheese", "meat", "chicken", "beef", "fish", "vegetable", "fruit",
    "apple", "banana", "orange", "grape", "strawberry", "blueberry", "melon",
    "peach", "plum", "pear", "lemon", "lime", "mango", "pineapple", "papaya",
    "kitchen", "bathroom", "bedroom", "livingroom", "garage", "garden", "yard",
    "car", "bike", "bus", "train", "taxi", "uber", "lyft", "plane", "boat",
    "shop", "store", "market", "supermarket", "restaurant", "cafe", "bar",
    "gym", "park", "beach", "mountain", "hill", "river", "lake", "ocean", "sea",
    "sky", "cloud", "rain", "snow", "sun", "moon", "star", "wind", "storm",
    "thunder", "lightning", "fog", "mist", "weather", "forecast", "temperature",
    "degree", "celsius", "fahrenheit", "hot", "cold", "warm", "cool", "humid",
    "dry", "wet", "clear", "cloudy", "sunny", "windy", "rainy", "snowy",
    "price", "cost", "cheap", "expensive", "affordable", "discount", "sale",
    "buy", "sell", "pay", "send", "receive", "transfer", "withdraw", "deposit",
    "bank", "cash", "card", "credit", "debit", "account", "balance", "budget",
    "money", "dollar", "euro", "pound", "yen", "yuan", "rupee", "bitcoin",
    "news", "headline", "article", "story", "report", "update", "alert", "warning",
    "error", "bug", "crash", "fail", "success", "working", "broken", "fix",
    "update", "upgrade", "download", "upload", "install", "uninstall", "delete",
    "file", "folder", "directory", "document", "photo", "video", "audio", "music",
    "image", "picture", "screenshot", "clip", "recording", "podcast", "show",
    "movie", "film", "series", "episode", "season", "trailer", "review",
    "recipe", "ingredient", "instruction", "direction", "step", "tip", "trick",
    "idea", "plan", "goal", "strategy", "decision", "choice", "option", "alternative",
    "problem", "solution", "answer", "question", "reason", "explanation",
    "example", "sample", "test", "exam", "quiz", "homework", "assignment", "project",
    "work", "job", "career", "business", "meeting", "presentation", "report",
    "budget", "plan", "schedule", "deadline", "priority", "task", "errand",
    "call", "text", "email", "message", "voicemail", "letter", "note", "memo",
    "address", "phone", "number", "name", "date", "birth", "age", "gender",
    "male", "female", "other", "mr", "mrs", "ms", "miss", "dr", "prof", "sir",
    "madam", "friend", "family", "mom", "dad", "mother", "father", "sister",
    "brother", "son", "daughter", "cousin", "aunt", "uncle", "grandma", "grandpa",
    "wife", "husband", "partner", "colleague", "boss", "employee", "client",
    "customer", "patient", "doctor", "nurse", "teacher", "student", "manager",
    "director", "president", "ceo", "coo", "cfo", "cto", "vp", "lead", "head",
    "jarvis", "alexa", "siri", "google", "cortana", "echo", "homepod", "nest",
}

_recognizer = sr.Recognizer()
_calibrated = False
_groq_client = None
_last_avg_logprob: float | None = None   # set by _transcribe_groq, checked by validate_input
_groq_ready = threading.Event()
_local_whisper_model: Any = None
_local_whisper_lock = threading.Lock()
_vad_model: Any = None
_vad_lock = threading.Lock()
_get_speech_timestamps = None
_noise_reduction_missing_logged = False
_rnnoise_missing_logged         = False

# ── Recalibration + AGC drift tracking ────────────────────────────────────────
_last_calibration_time:   float = 0.0
_calibrated_rms_baseline: float = 0.0
_agc_recal_count:         int   = 0
_AGC_RECAL_EVERY:         int   = 20   # recalibrate AGC every N wakes
_needs_clarification:     bool  = False

# ── Mic AGC state ──────────────────────────────────────────────────────────────
_MIC_GAIN_FACTOR: float = float(cfg.get("stt", "mic_gain_factor", default=1.0))
_agc_calibrated = False
_agc_lock = threading.Lock()

# ── False wake tracking ────────────────────────────────────────────────────────
_false_wake_times: list = []
_false_wake_lock = threading.Lock()
_FALSE_WAKE_WINDOW_S = 60
_FALSE_WAKE_THRESHOLD = 3

# GPU device selection — torch is a whisper dependency
_GPU_DEVICE: str = "cpu"
_GPU_FP16: bool = False


def _configure_recognizer() -> None:
    """Apply runtime STT tuning that should remain active after calibration."""
    _recognizer.dynamic_energy_threshold = True
    _recognizer.dynamic_energy_adjustment_damping = _DYNAMIC_ENERGY_DAMPING
    _recognizer.dynamic_energy_ratio = _DYNAMIC_ENERGY_RATIO
    _recognizer.pause_threshold = _PAUSE_TH
    _recognizer.phrase_threshold = _PHRASE_TH
    _recognizer.non_speaking_duration = _NON_SPEAKING
    # FIX: Clamp energy threshold to configured floor/ceiling
    _clamp_energy()


_gpu_detected = False

def _detect_gpu() -> None:
    """Detect CUDA GPU and set device/fp16 flags for Whisper.
    FIX (M1): Now called lazily only when local Whisper fallback is needed,
    instead of at import time. Saves ~300MB RAM on Pi 4 (no CUDA).
    """
    global _GPU_DEVICE, _GPU_FP16, _gpu_detected
    if _gpu_detected:
        return  # Already detected
    try:
        import torch
        if torch.cuda.is_available():
            _GPU_DEVICE = "cuda"
            _GPU_FP16 = True
            logger.info(
                "Whisper GPU: CUDA detected — using %s (fp16=%s)",
                torch.cuda.get_device_name(0),
                _GPU_FP16,
            )
        else:
            _GPU_DEVICE = "cpu"
            _GPU_FP16 = False
            logger.info("Whisper GPU: No CUDA — using CPU")
    except ImportError:
        _GPU_DEVICE = "cpu"
        _GPU_FP16 = False
        logger.info("Whisper GPU: torch not available — using CPU")
    _gpu_detected = True


# FIX (M1): Do NOT call _detect_gpu() at import time — lazy-load only when needed.
# Set defaults to CPU to avoid importing torch (~300MB) at startup.
_GPU_DEVICE = "cpu"
_GPU_FP16 = False


def _clamp_energy() -> None:
    """Enforce energy floor/ceiling so dynamic adjustment can't go to 0 or spike."""
    current = _recognizer.energy_threshold
    clamped = max(_ENERGY_FLOOR, min(_ENERGY_CEIL, current))
    if clamped != current:
        logger.debug("Energy threshold clamped: %.0f -> %.0f", current, clamped)
        _recognizer.energy_threshold = clamped
    # Also feed current threshold into rolling window for monitoring
    try:
        state.record_energy(current)
    except Exception:
        pass


def nudge_energy_down() -> None:
    """Pull the energy threshold 30% toward the floor after a noise/rejection event.

    Prevents the dynamic recognizer from staying deaf after a background-noise
    burst inflates the threshold (e.g., TV audio, music bleed-through).
    """
    current = _recognizer.energy_threshold
    target  = max(_ENERGY_FLOOR, current * 0.7)
    if target < current:
        logger.debug("Energy nudged down after noise rejection: %.0f -> %.0f", current, target)
        _recognizer.energy_threshold = target


_configure_recognizer()


def calibrate_agc(audio_np: np.ndarray) -> None:
    """Sample audio after first wake, set _MIC_GAIN_FACTOR so peak = 80% of float32 range."""
    global _MIC_GAIN_FACTOR, _agc_calibrated, _calibrated_rms_baseline
    with _agc_lock:
        if _agc_calibrated:
            return
        peak = float(np.max(np.abs(audio_np))) if audio_np.size > 0 else 0.0
        target_peak = 0.8
        if peak > 0.01:
            _MIC_GAIN_FACTOR = min(target_peak / peak, 10.0)
        rms = float(np.sqrt(np.mean(audio_np ** 2))) if audio_np.size > 0 else 0.0
        _calibrated_rms_baseline = max(rms, 0.01)
        _agc_calibrated = True
        logger.info("AGC calibrated: peak=%.4f rms=%.4f gain=%.2fx", peak, rms, _MIC_GAIN_FACTOR)


def apply_agc(audio_np: np.ndarray) -> np.ndarray:
    """Apply MIC_GAIN_FACTOR and clip to int16 range (as float32 in [-1, 1])."""
    if _MIC_GAIN_FACTOR == 1.0:
        return audio_np
    gained = audio_np * _MIC_GAIN_FACTOR
    return np.clip(gained, -1.0, 1.0).astype(np.float32)


def record_false_wake() -> None:
    """Track empty-STT results after wake word. 3 in 60s → bump Porcupine sensitivity."""
    global _false_wake_times
    now = time.time()
    with _false_wake_lock:
        _false_wake_times = [t for t in _false_wake_times if now - t < _FALSE_WAKE_WINDOW_S]
        _false_wake_times.append(now)
        count = len(_false_wake_times)
    if count >= _FALSE_WAKE_THRESHOLD:
        try:
            from .wake_word import bump_oww_threshold
            bump_oww_threshold(0.05)
            logger.warning("False wake threshold hit (%d in %ds) — bumped sensitivity +0.1",
                           count, _FALSE_WAKE_WINDOW_S)
        except Exception as e:
            logger.warning("False wake: could not bump sensitivity: %s", e)
        with _false_wake_lock:
            _false_wake_times.clear()


# ── Groq client init ───────────────────────────────────────────────────────────
def _init_groq():
    global _groq_client
    api_key = os.getenv("GROQ_API_KEY", "")
    if not api_key:
        logger.error(
            "GROQ_API_KEY not set in .env. "
            "Get a free key at https://console.groq.com and add it to .env"
        )
        state.set_cap("groq_stt", False)
        _groq_ready.set()
        return
    try:
        from groq import Groq
        _groq_client = Groq(api_key=api_key, timeout=8.0)
        state.set_cap("groq_stt", True)
        logger.info("Groq STT ready (model: %s).", _GROQ_MODEL)
        print(f"  Groq STT ready ({_GROQ_MODEL}).")
    except ImportError:
        logger.error(
            "groq package not installed. Run: pip install groq"
        )
        state.set_cap("groq_stt", False)
    finally:
        _groq_ready.set()


def _init_local_whisper() -> None:
    """Load the local Whisper fallback model once at startup."""
    global _local_whisper_model
    # FIX (M1): Lazy GPU detection — only import torch when actually needed
    _detect_gpu()

    model_name = str(cfg.get("stt", "whisper_model", default="tiny") or "tiny").strip()
    try:
        import whisper
    except ImportError:
        logger.warning("Local Whisper fallback unavailable - openai-whisper not installed.")
        state.set_cap("local_whisper_stt", False)
        state.whisper_ready.set()
        return

    try:
        with _local_whisper_lock:
            if _local_whisper_model is None:
                _local_whisper_model = whisper.load_model(model_name, device=_GPU_DEVICE)
        state.set_cap("local_whisper_stt", True)
        logger.info("Local Whisper fallback ready (model: %s, device: %s).", model_name, _GPU_DEVICE)
    except Exception as e:
        logger.warning("Local Whisper init failed: %s", e)
        state.set_cap("local_whisper_stt", False)
    finally:
        state.whisper_ready.set()


def _init_vad() -> None:
    """Load Silero VAD once so speech gating is warm during the session."""
    global _vad_model, _get_speech_timestamps

    try:
        from silero_vad import get_speech_timestamps, load_silero_vad
    except ImportError:
        logger.warning("Silero VAD unavailable - silero-vad not installed.")
        state.set_cap("silero_vad", False)
        return

    try:
        with _vad_lock:
            if _vad_model is None:
                _vad_model = load_silero_vad()
                _get_speech_timestamps = get_speech_timestamps
        state.set_cap("silero_vad", True)
        logger.info("Silero VAD ready.")
    except Exception as e:
        logger.warning("Silero VAD init failed: %s", e)
        state.set_cap("silero_vad", False)


# Init in a background thread so startup isn't blocked
threading.Thread(target=_init_groq, daemon=True, name="groq-init").start()
threading.Thread(target=_init_local_whisper, daemon=True, name="local-whisper-init").start()
threading.Thread(target=_init_vad, daemon=True, name="silero-vad-init").start()


# ── Calibrate ONCE at startup ──────────────────────────────────────────────────
def calibrate_ambient():
    """
    Measure room noise floor once at startup.
    Keep dynamic threshold adjustment enabled so the recognizer can adapt
    when room noise changes later in the session.
    Called from main.py exactly once.
    """
    global _calibrated, _last_calibration_time
    if _calibrated:
        return
    try:
        _configure_recognizer()
        with sr.Microphone() as source:
            logger.info("Calibrating ambient noise (%.1fs)...", _CALIBRATION_S)
            _recognizer.adjust_for_ambient_noise(source, duration=_CALIBRATION_S)

        _configure_recognizer()
        _calibrated = True
        _last_calibration_time = time.time()   # Prevent auto-recal for the next interval
        state.record_energy(_recognizer.energy_threshold)
        logger.info(
            "Calibration done. threshold=%.0f (dynamic=%s)",
            _recognizer.energy_threshold,
            _recognizer.dynamic_energy_threshold,
        )
    except Exception as e:
        logger.warning("Calibration failed: %s", e)


def maybe_recalibrate(was_silent: bool = False) -> None:
    """Trigger a background ambient-noise recalibration if the interval has elapsed.
    Only runs when was_silent=True (e.g., after a WaitTimeoutError) so we don't
    open the mic mid-conversation."""
    global _last_calibration_time
    if not was_silent:
        return
    now = time.time()
    if now - _last_calibration_time < _RECALIBRATE_INTERVAL_S:
        return
    _last_calibration_time = now

    def _recal() -> None:
        global _calibrated
        try:
            _configure_recognizer()
            with sr.Microphone() as source:
                logger.info("Auto-recalibrating ambient noise (1s)...")
                _recognizer.adjust_for_ambient_noise(source, duration=1.0)
            _configure_recognizer()
            _calibrated = True
            logger.info(
                "Auto-recalibration done. threshold=%.0f", _recognizer.energy_threshold
            )
        except Exception as e:
            logger.debug("Auto-recalibration skipped: %s", e)

    threading.Thread(target=_recal, daemon=True, name="stt-recal").start()


def _build_groq_transcription_kwargs() -> dict[str, object]:
    kwargs: dict[str, object] = {
        "model":       _GROQ_MODEL,
        "temperature": 0.0,
        "language":    _GROQ_LANGUAGE or "en",
    }
    prompt = _get_dynamic_prompt()
    if prompt:
        kwargs["prompt"] = prompt
    return kwargs


# ── Hallucination filter ───────────────────────────────────────────────────────
def _is_hallucination(text: str) -> bool:
    """Return True if text looks like Whisper noise/hallucination."""
    s = text.strip().lower()
    for ch in ".!?,;:":
        s = s.replace(ch, "")
    s = s.strip()
    if len(s) < 3:
        return True
    if s in _HALLUCINATIONS:
        return True
    if all(not c.isalpha() for c in s):
        return True
    for marker in ["[music]", "(music)", "[applause]", "[singing]", "[laughter]"]:
        if marker in text.lower():
            return True
    # FIX: Detect foreign-script hallucinations (Korean, Chinese, Arabic, etc.)
    # Whisper sometimes outputs random foreign text when hearing noise.
    ascii_letters = sum(1 for c in s if c.isascii() and c.isalpha())
    all_letters = sum(1 for c in s if c.isalpha())
    if all_letters > 3 and ascii_letters / max(all_letters, 1) < 0.7:
        logger.debug("Hallucination: too many non-ASCII chars in '%s'", s[:60])
        return True
    return False


# ── Gibberish detection ────────────────────────────────────────────────────────
def _is_gibberish(text: str) -> bool:
    """
    Return True if transcript looks like Whisper mishearing / gibberish.

    Never rejects:
      - Transcripts under 5 words (short commands are almost always real)
      - Transcripts starting with "jarvis"

    Rejects when:
      - 4+ consecutive nonsense words (no vowels, not in dictionary)
      - More than 60% of words in a long transcript are unknown
    """
    words = text.strip().split()
    if len(words) < 5:
        return False

    if words[0].lower() == "jarvis":
        return False

    vowel_set = set("aeiouAEIOU")
    consecutive_nonsense = 0
    max_consecutive = 0
    unknown_count = 0
    checked_count = 0

    for w in words:
        w_lower = w.lower().strip(".,!?:;\"'")
        if not w_lower:
            continue
        checked_count += 1
        has_vowel = any(c in vowel_set for c in w_lower)
        in_dict = w_lower in _BASIC_WORDS
        if not in_dict:
            unknown_count += 1
        if not has_vowel and not in_dict and len(w_lower) > 2:
            consecutive_nonsense += 1
            max_consecutive = max(max_consecutive, consecutive_nonsense)
        else:
            consecutive_nonsense = 0

    if max_consecutive >= 4:
        logger.debug("Gibberish: %d consecutive nonsense words in '%s'", max_consecutive, text[:60])
        return True

    # FIX: If >60% of words in a long transcript are unknown, it's likely noise
    if checked_count >= 8 and unknown_count / max(checked_count, 1) > 0.6:
        logger.debug("Gibberish: %d/%d unknown words in '%s'", unknown_count, checked_count, text[:60])
        return True

    return False


# ── Jarvis self-echo patterns ─────────────────────────────────────────────────
_JARVIS_ECHO_PREFIXES = (
    "i can certainly", "of course", "as an ai", "i'm jarvis",
    "let me", "alright", "sure thing", "absolutely", "certainly",
    "right away", "no problem", "you bet",
)


# ── Input validation ──────────────────────────────────────────────────────────
def validate_input(text: str) -> tuple[bool, str]:
    """
    Gate every STT transcript before it reaches the AI.

    Returns (True, "ok")        — input looks real, send to AI
    Returns (False, reason_str)  — junk/noise/echo, silently discard

    Runs in O(n) time with low constant — must stay fast on every voice hit.
    """
    global _last_avg_logprob

    if not text or not text.strip():
        return False, "empty"

    s = text.strip()
    words = s.split()

    # Rule 1 — too short: only reject truly empty/single-char "words"
    # FIX: Allow single-word commands ("stop", "pause", "help") through
    if len(words) == 1 and len(words[0]) < 3:
        return False, "too_short"

    # Rule 2 — too repetitive: >60% of words are identical.
    # Allow very short repeated phrases such as names spoken twice.
    lower_words = [w.lower() for w in words]
    if len(lower_words) > 2:
        counts = Counter(lower_words)
        most_common_count = counts.most_common(1)[0][1]
        if most_common_count / len(lower_words) > 0.6:
            return False, "too_repetitive"

    # Rule 3 — nonsense pattern: 3+ consecutive non-English words
    vowel_set = set("aeiouAEIOU")
    consecutive_nonsense = 0
    for w in words:
        w_clean = w.strip(".,!?:;\"'")
        if not w_clean:
            continue
        # A "real" word: has a vowel OR is in our basic dictionary
        has_vowel = any(c in vowel_set for c in w_clean)
        in_dict = w_clean.lower() in _BASIC_WORDS
        if not has_vowel and not in_dict and len(w_clean) > 2:
            consecutive_nonsense += 1
            if consecutive_nonsense >= 3:
                return False, "gibberish"
        else:
            consecutive_nonsense = 0

    # Rule 4 — looks like Jarvis echoing itself
    s_lower = s.lower()
    for prefix in _JARVIS_ECHO_PREFIXES:
        if s_lower.startswith(prefix):
            return False, "jarvis_echo"

    # Rule 5 — all punctuation/symbols: <50% letters after stripping
    letters = [c for c in s if c.isalpha()]
    if len(letters) / max(len(s), 1) < 0.5:
        return False, "mostly_symbols"

    # Rule 6 — Groq low confidence (avg_logprob < -1.0)
    if _last_avg_logprob is not None and _last_avg_logprob < -1.0:
        _last_avg_logprob = None   # reset after use
        return False, "low_confidence"

    # Rule 7 — suspiciously long transcript: real voice commands are rarely >15 words.
    # Whisper hallucinates long paragraphs of semi-coherent English on noise.
    if len(words) > 15:
        unknown = sum(1 for w in lower_words if w.strip(".,!?:;\"'") not in _BASIC_WORDS)
        if unknown / max(len(words), 1) > 0.4:
            _last_avg_logprob = None
            return False, "long_gibberish"

    # Reset after checking
    _last_avg_logprob = None
    return True, "ok"


# ── Save audio as 16kHz mono WAV ───────────────────────────────────────────────
def _audio_to_numpy(audio: sr.AudioData, sample_rate: int = _SAMPLE_RATE) -> np.ndarray:
    """Convert SpeechRecognition AudioData into float32 mono samples in [-1, 1]."""
    raw = audio.get_raw_data(convert_rate=sample_rate, convert_width=_SAMPLE_WIDTH)
    audio_np = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if audio_np.size == 0:
        return np.zeros(0, dtype=np.float32)
    return audio_np / 32768.0


def _save_wav(audio: sr.AudioData | np.ndarray, path: str, sample_rate: int = _SAMPLE_RATE):
    """
    Write AudioData or float32 numpy audio to a proper 16kHz mono WAV file.
    """
    if isinstance(audio, sr.AudioData):
        raw = audio.get_raw_data(convert_rate=sample_rate, convert_width=_SAMPLE_WIDTH)
    else:
        clipped = np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0)
        raw = (clipped * 32767.0).astype(np.int16).tobytes()

    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(_SAMPLE_WIDTH)   # 16-bit
        wf.setframerate(sample_rate)
        wf.writeframes(raw)


def preprocess_audio(audio_np: np.ndarray, sample_rate: int = _SAMPLE_RATE) -> np.ndarray:
    """rnnoise → noisereduce → AGC → normalize, on every captured chunk."""
    global _noise_reduction_missing_logged, _rnnoise_missing_logged

    cleaned = np.asarray(audio_np, dtype=np.float32)
    if cleaned.size == 0:
        return cleaned

    # rnnoise (RNNoise — neural noise suppressor, best quality)
    if NOISE_SUPPRESSION_ENABLED:
        try:
            import rnnoise
            pcm_int16 = (np.clip(cleaned, -1.0, 1.0) * 32767).astype(np.int16)
            denoised = rnnoise.reduce_noise(pcm_int16, sample_rate)
            cleaned = denoised.astype(np.float32) / 32768.0
        except ImportError:
            if not _rnnoise_missing_logged:
                logger.warning("rnnoise not installed — falling back to noisereduce (pip install rnnoise)")
                _rnnoise_missing_logged = True
            # fallback: noisereduce
            try:
                import noisereduce as nr
                cleaned = nr.reduce_noise(y=cleaned, sr=sample_rate, stationary=False, prop_decrease=0.8)
            except ImportError:
                if not _noise_reduction_missing_logged:
                    logger.warning("Noise reduction unavailable - noisereduce not installed.")
                    _noise_reduction_missing_logged = True
            except Exception as e:
                logger.warning("Noise reduction failed: %s", e)
        except Exception as e:
            logger.warning("rnnoise failed: %s", e)

    cleaned = np.asarray(cleaned, dtype=np.float32)

    # Apply Mic AGC
    cleaned = apply_agc(cleaned)

    max_val = float(np.max(np.abs(cleaned))) if cleaned.size else 0.0
    if max_val > 0:
        cleaned = cleaned / (max_val + 1e-9)
    return cleaned


def contains_speech(audio_np: np.ndarray, sample_rate: int = _SAMPLE_RATE) -> bool:
    """Run Silero VAD over the cleaned audio and return True when speech is present."""
    if audio_np.size == 0:
        return False

    if _vad_model is None or _get_speech_timestamps is None:
        return True

    try:
        import torch

        tensor = torch.FloatTensor(audio_np)
        timestamps = _get_speech_timestamps(
            tensor,
            _vad_model,
            sampling_rate=sample_rate,
            threshold=_VAD_THRESHOLD,
        )
        return len(timestamps) > 0
    except Exception as e:
        logger.warning("Silero VAD failed: %s", e)
        return True


def _stream_listen_vad(
    timeout_s: float = 4.0,
    post_speech_ms: int = 400,
) -> "sr.AudioData | None":
    """
    Stream mic audio with real-time Silero VAD for fast end-of-speech detection.

    Returns AudioData when speech completes, None if VAD/PyAudio unavailable.
    Raises sr.WaitTimeoutError if no speech is detected within timeout_s.

    Advantages over sr.Recognizer.listen():
      - Returns ~400ms after speech ends instead of waiting for pause_threshold (800ms)
      - Pre-roll buffer avoids clipping the start of the utterance
    """
    if _vad_model is None or _get_speech_timestamps is None:
        return None  # Caller should fall back to sr.Recognizer.listen()

    try:
        import pyaudio
        import torch  # noqa: F401 — needed by contains_speech()
    except ImportError:
        return None

    RATE = _SAMPLE_RATE
    CHUNK = 1024   # 64 ms at 16 kHz

    # Speech *onset* detection needs a longer window — get_speech_timestamps
    # requires ≥ 400 ms of context to reliably fire.  8 chunks = 512 ms.
    ONSET_WIN_CHUNKS = 8

    # End-of-speech detection: 3 chunks (192 ms) is sufficient once speech
    # is already established and we're just watching for trailing silence.
    EOD_WIN_CHUNKS = 3

    POST_CHUNKS = max(1, int(post_speech_ms / 1000 * RATE / CHUNK))

    pa     = pyaudio.PyAudio()
    stream = None
    try:
        stream = pa.open(
            format=pyaudio.paInt16, channels=1, rate=RATE,
            input=True, frames_per_buffer=CHUNK,
        )

        onset_win:  list[bytes]      = []   # sliding window used for onset detection
        eod_win:    list[np.ndarray] = []   # rolling window used for end-of-speech
        frames:     list[bytes]      = []
        speech_started = False
        silence_count  = 0
        start_time     = time.time()

        while True:
            elapsed = time.time() - start_time
            if not speech_started and elapsed > timeout_s:
                raise sr.WaitTimeoutError("No speech detected (VAD)")
            if elapsed > timeout_s + 15:
                break  # Hard safety limit for very long commands

            data     = stream.read(CHUNK, exception_on_overflow=False)
            chunk_np = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0

            if not speech_started:
                # Maintain a sliding onset window (also acts as pre-roll buffer)
                onset_win.append(data)
                if len(onset_win) > ONSET_WIN_CHUNKS:
                    onset_win.pop(0)

                # Only run VAD once we have a full onset window (≥ 512 ms)
                if len(onset_win) >= ONSET_WIN_CHUNKS:
                    window_audio = np.concatenate([
                        np.frombuffer(d, dtype=np.int16).astype(np.float32) / 32768.0
                        for d in onset_win
                    ])
                    if contains_speech(window_audio, RATE):
                        speech_started = True
                        frames.extend(onset_win)   # include pre-roll
                        onset_win.clear()
            else:
                frames.append(data)
                eod_win.append(chunk_np)
                if len(eod_win) > EOD_WIN_CHUNKS:
                    eod_win.pop(0)

                if len(eod_win) >= EOD_WIN_CHUNKS:
                    eod_audio = np.concatenate(eod_win)
                    if not contains_speech(eod_audio, RATE):
                        silence_count += 1
                        if silence_count >= POST_CHUNKS:
                            break  # End-of-speech detected
                    else:
                        silence_count = 0

        if not frames:
            raise sr.WaitTimeoutError("No speech captured (VAD)")

        return sr.AudioData(b"".join(frames), RATE, 2)

    except sr.WaitTimeoutError:
        raise
    except Exception as e:
        logger.debug("Streaming VAD listen failed (%s) — using sr.Recognizer fallback", e)
        return None  # Signal caller to use fallback
    finally:
        if stream:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        try:
            pa.terminate()
        except Exception:
            pass


def _extract_transcript_text(result: Any) -> str:
    if isinstance(result, dict):
        text = result.get("text", "")
    else:
        text = getattr(result, "text", "")
    return text.strip() if text else ""


# ── Groq transcription ─────────────────────────────────────────────────────────
def _transcribe_groq(audio: sr.AudioData | np.ndarray) -> str:
    """Send audio to Groq Whisper API and return transcribed text."""
    if not _groq_client:
        logger.warning("Groq client not ready — check GROQ_API_KEY in .env")
        return ""

    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as tmp:
            tmp_path = tmp.name

        _save_wav(audio, tmp_path)

        with open(tmp_path, "rb") as f:
            result = _groq_client.audio.transcriptions.create(
                file=(os.path.basename(tmp_path), f),
                **_build_groq_transcription_kwargs(),
            )

        text = _extract_transcript_text(result)
        global _last_avg_logprob, _needs_clarification
        _last_avg_logprob = getattr(result, "avg_logprob", None)
        if _is_hallucination(text) or _is_gibberish(text):
            # Audio was heard but filtered — flag for clarification if confidence was LOW
            if _last_avg_logprob is not None and _last_avg_logprob < -1.0:
                _needs_clarification = True
            return ""
        return text

    except Exception as e:
        logger.error("Groq transcription error: %s", e)
        return ""
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def local_whisper_transcribe(audio_np: np.ndarray, sample_rate: int = _SAMPLE_RATE) -> str:
    """Fallback transcription using the already-loaded local Whisper model."""
    if not state.whisper_ready.wait(timeout=15):
        logger.warning("Local Whisper fallback not ready yet.")
        return ""

    if _local_whisper_model is None:
        logger.warning("Local Whisper fallback unavailable.")
        return ""

    try:
        result = _local_whisper_model.transcribe(
            np.asarray(audio_np, dtype=np.float32),
            fp16=bool(_GPU_FP16 and _GPU_DEVICE == "cuda"),
            language=_GROQ_LANGUAGE or "en",
            initial_prompt=_GROQ_PROMPT,
            temperature=0.0,
        )
        text = _extract_transcript_text(result)
        if _is_hallucination(text) or _is_gibberish(text):
            return ""
        return text
    except Exception as e:
        logger.error("Local Whisper transcription error: %s", e)
        return ""


# ── Fallback: Google STT ───────────────────────────────────────────────────────
def _transcribe_google(audio: sr.AudioData) -> str:
    """Fallback if Groq key is not set."""
    try:
        return _recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        return ""
    except sr.RequestError as e:
        logger.error("Google STT error: %s", e)
        return ""


_MIN_AUDIO_DURATION_S = float(cfg.get("stt", "min_audio_duration", default=0.4))
_MIN_AUDIO_RMS        = int  (cfg.get("stt", "min_audio_rms",      default=100))


def _transcribe_audio(audio: sr.AudioData) -> str:
    """
    Raw Audio -> Noise Reduction -> VAD -> Groq (xN retries) -> Local Whisper fallback.
    """
    # Discard clips that are too short — Groq returns garbage on <0.4s audio
    try:
        duration_s = len(audio.frame_data) / (audio.sample_rate * audio.sample_width)
        if duration_s < _MIN_AUDIO_DURATION_S:
            logger.debug("Audio too short (%.2fs < %.2fs) — skipping", duration_s, _MIN_AUDIO_DURATION_S)
            return ""
    except Exception:
        pass

    cleaned_audio = preprocess_audio(_audio_to_numpy(audio))

    # Explicit RMS check — catches silence when Silero VAD is not installed
    if cleaned_audio.size > 0:
        rms = float(np.sqrt(np.mean(cleaned_audio ** 2)) * 32767)
        if rms < _MIN_AUDIO_RMS:
            logger.debug("Audio RMS too low (%.1f < %d) — likely silence, skipping", rms, _MIN_AUDIO_RMS)
            return ""

    if not contains_speech(cleaned_audio):
        logger.info("VAD: No speech detected - skipping transcription")
        return ""

    if _groq_ready.wait(timeout=15) and _groq_client:
        for attempt in range(_MAX_GROQ_RETRIES):
            text = _transcribe_groq(cleaned_audio)
            if text.strip():
                return text
            if attempt < _MAX_GROQ_RETRIES - 1:
                logger.info("Groq returned empty transcript, retrying (%d/%d)...", attempt + 2, _MAX_GROQ_RETRIES)
                time.sleep(_GROQ_RETRY_DELAY_S * random.uniform(0.8, 1.4))

        logger.warning(
            "Groq transcription empty after %d retries - falling back to local Whisper",
            _MAX_GROQ_RETRIES,
        )
        return local_whisper_transcribe(cleaned_audio)

    logger.warning("Groq unavailable, using local Whisper fallback.")
    text = local_whisper_transcribe(cleaned_audio)
    if text.strip():
        return text

    logger.warning("Local Whisper unavailable, using Google STT fallback.")
    return _transcribe_google(audio)


# ── Public listen() ────────────────────────────────────────────────────────────
def listen() -> str:
    """
    Capture one spoken phrase and return transcribed text.

    Steps:
      1. Pause music
      2. Beep OUTSIDE mic context so its echo is never recorded
      3. 0.25 s pause for echo to decay
      4. Stream audio with Silero VAD (fast end-of-speech ≈ 400 ms after speech ends),
         falling back to sr.Recognizer.listen() when VAD is unavailable.
      5. Noise-reduce + VAD-gate the captured audio.
      6. Send to Groq Whisper Large v3 Turbo (~200 ms), retry on empty.
      7. Fall back to local Whisper then Google STT if Groq is unavailable.
      8. Resume music always.
      9. Speak clarification if audio was heard but confidence was uncertain.
      10. Return transcribed text or "" if nothing heard.
    """
    from .tts import pause_music, unpause_music, beep as _beep, is_speaking as _is_speaking
    from .tts import get_tts_cooldown_remaining

    if _is_speaking.is_set():
        return ""

    cooldown = get_tts_cooldown_remaining()
    if cooldown > 0:
        logger.debug("Waiting %.2fs for TTS cooldown before listening", cooldown)
        time.sleep(cooldown)

    was_playing = pause_music()

    text       = ""
    _clarify   = False
    global _agc_recal_count, _agc_calibrated, _needs_clarification

    try:
        _beep(frequency=880, duration_ms=120)
        time.sleep(_MIC_SETTLE_S)

        # Reset clarification flag from previous call
        _needs_clarification = False

        audio = None

        # Optional: streaming VAD path (experimental — disabled by default).
        # Enable via stt.streaming_vad_enabled: true in config.yaml.
        if _STREAMING_VAD_ENABLED and _vad_model is not None and _get_speech_timestamps is not None:
            print("Listening... (VAD)")
            try:
                audio = _stream_listen_vad(
                    timeout_s=_LISTEN_TO,
                    post_speech_ms=_VAD_POST_SPEECH_MS,
                )
            except sr.WaitTimeoutError:
                raise  # Let outer handler deal with it

        # Default / fallback path: sr.Recognizer.listen()
        if audio is None:
            with sr.Microphone() as source:
                _clamp_energy()
                print(f"Listening... (energy threshold: {_recognizer.energy_threshold:.0f})")
                audio = _recognizer.listen(
                    source,
                    timeout           = _LISTEN_TO,
                    phrase_time_limit = _PHRASE_LIMIT,
                    snowboy_configuration=None,
                )
                _clamp_energy()
                state.record_energy(_recognizer.energy_threshold)

        if not _agc_calibrated:
            calibrate_agc(_audio_to_numpy(audio))

        text = _transcribe_audio(audio)

        if not text:
            record_false_wake()
            if _needs_clarification and _LOW_CONFIDENCE_CLARIFY:
                _clarify = True

        # Periodic AGC recalibration — reset every _AGC_RECAL_EVERY wakes
        _agc_recal_count += 1
        if _agc_recal_count >= _AGC_RECAL_EVERY:
            _agc_calibrated  = False
            _agc_recal_count = 0
            logger.debug("AGC scheduled for recalibration on next wake")

    except sr.WaitTimeoutError:
        # NOTE: Do NOT call maybe_recalibrate() here — it opens the mic in a
        # background thread, which races with the next retry listen() call in
        # the follow-up session.  Recalibration is safe to run only when the
        # session is going back to sleep (see main.py follow-up handler).
        record_false_wake()
    except Exception as e:
        logger.error("Listen error: %s", e)
    finally:
        if was_playing:
            unpause_music()

    # Speak clarification AFTER music is resumed (speak() handles its own music pause)
    if _clarify:
        try:
            from .tts import speak as _tts_clarify
            _tts_clarify("Sorry, could you repeat that?")
        except Exception:
            pass

    return text
