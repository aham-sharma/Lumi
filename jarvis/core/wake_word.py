"""
jarvis/core/wake_word.py - Always-on wake word detection.

Key design:
  - OpenWakeWord runs in a PERSISTENT background thread from startup (primary, no API key)
  - It reads from the microphone INPUT device directly via PyAudio
  - pygame plays music through the speaker OUTPUT device
  - Input and output are completely separate — they never conflict
  - Music does NOT pause for wake word detection
  - Say "Hey Jarvis" at ANY time — mid-song, mid-response, anytime — it works
  - WAKE WORD INTERRUPTION: if Jarvis is speaking and "Hey Jarvis" is detected,
    the speech is stopped immediately and we go straight into listen mode
  - Porcupine (pvporcupine) is kept as an optional fallback if PICOVOICE_ACCESS_KEY is set

Primary:  pip install openwakeword
          python -m openwakeword.download hey_jarvis
Fallback: pip install pvporcupine pvrecorder  (requires PICOVOICE_ACCESS_KEY)
"""
from __future__ import annotations
import logging
import os
import threading
import time

from .config import cfg
from .session import SessionPhase, voice_session

logger = logging.getLogger("jarvis.wake")

_enabled           = cfg.get("wake_word", "enabled", default=True)
_DEBOUNCE_S        = float(cfg.get("wake_word", "debounce_seconds",              default=2.0))
_TTS_ECHO_WINDOW_S = float(cfg.get("wake_word", "tts_echo_window_s",             default=0.5))
_OWW_DECAY_INTERVAL = float(cfg.get("wake_word", "sensitivity_decay_interval_s", default=300))

# OWW threshold — can be bumped up at runtime by false-wake tracker
_oww_threshold: float = float(cfg.get("wake_word", "oww_threshold", default=0.5))
_DEFAULT_OWW_THRESHOLD: float = _oww_threshold

# Event that fires when wake word is detected.
# wait_for_wake_word() blocks on this; background thread sets it.
_wake_event     = threading.Event()
_thread_ready   = threading.Event()
_shutdown_event = threading.Event()
_started        = False
_watchdog_failures = 0
_last_trigger_time: float = 0.0

def was_interrupted() -> bool:
    """Returns True if the last wake word event was a mid-speech interruption."""
    return voice_session.snapshot().wake_interrupted


def clear_interrupted():
    """Clear the interrupted flag after it has been handled."""
    try:
        from .tts import clear_interrupted as clear_tts_interrupted

        clear_tts_interrupted()
    except Exception:
        voice_session.consume_interruption()


def _trigger_wake():
    """Set the wake event and handle interruption if speech is in progress."""
    global _last_trigger_time
    # FIX: Debounce protection — prevent rapid double-triggers
    now = time.time()
    if now - _last_trigger_time < _DEBOUNCE_S:
        logger.debug("Wake word debounced (%.1fs since last)", now - _last_trigger_time)
        return
    _last_trigger_time = now
    try:
        from .tts import is_interrupted, is_speaking, set_interrupted, stop_speaking
        snapshot = voice_session.snapshot()
        waking_from_sleep = snapshot.phase in {SessionPhase.SLEEPING, SessionPhase.WAITING_WAKE}
        waking_from_sleep = waking_from_sleep or snapshot.resume_phase in {
            SessionPhase.SLEEPING,
            SessionPhase.WAITING_WAKE,
        }
        interruptible_response = is_speaking.is_set() or snapshot.phase == SessionPhase.PROCESSING

        if interruptible_response:
            if is_interrupted():
                return
            logger.info("Wake word detected during speech — interrupting.")
            stop_speaking()
            set_interrupted()
            if waking_from_sleep:
                _wake_event.set()
            return
        if waking_from_sleep:
            voice_session.mark_awake(interrupted=False)
            _wake_event.set()
        return
    except Exception:
        pass

    _wake_event.set()



def _trigger_watchdog_restart():
    """Called when the porcupine thread exits unexpectedly. Triggers a restart."""
    global _watchdog_failures, _started
    _watchdog_failures += 1
    if _watchdog_failures >= 3:
        logger.error(
            "Wake word thread crashed %d times — not restarting automatically. "
            "Check your microphone and PICOVOICE_ACCESS_KEY.",
            _watchdog_failures,
        )
        return
    logger.warning(
        "Wake word thread died (failure %d). Restarting in 5s...",
        _watchdog_failures,
    )
    time.sleep(5)
    _started = False
    _thread_ready.clear()
    start_background_listener()
    # Reset failure count after a successful restart so long-running sessions
    # don't accumulate stale failures and hit the cap prematurely.
    if _thread_ready.is_set():
        _watchdog_failures = 0


def _sensitivity_decay_thread():
    """Gradually return OWW threshold toward default when false-wake pressure eases."""
    global _oww_threshold
    while not _shutdown_event.is_set():
        _shutdown_event.wait(timeout=_OWW_DECAY_INTERVAL)
        if _shutdown_event.is_set():
            break
        if _oww_threshold > _DEFAULT_OWW_THRESHOLD + 0.01:
            _oww_threshold = max(_DEFAULT_OWW_THRESHOLD, _oww_threshold - 0.05)
            logger.info(
                "OWW threshold decayed to %.2f (target: %.2f)",
                _oww_threshold, _DEFAULT_OWW_THRESHOLD,
            )


def _run_openwakeword():
    """
    Primary wake word listener using openwakeword — no API key required.

    Install:  pip install openwakeword
    Model:    configure wake_word.oww_model in config.yaml (default: hey_jarvis)
              Download with: python -m openwakeword.download hey_jarvis
    """
    global _oww_threshold
    try:
        from openwakeword.model import Model as OWWModel
        import numpy as _np
    except ImportError:
        logger.warning(
            "openwakeword not installed — wake word disabled. Run: pip install openwakeword"
        )
        _thread_ready.set()
        return

    model_name = str(cfg.get("wake_word", "oww_model", default="hey_jarvis"))

    try:
        oww = OWWModel(wakeword_models=[model_name], inference_framework="onnx")
    except Exception as e:
        logger.warning("OpenWakeWord model '%s' failed to load: %s — trying auto-download...", model_name, e)
        try:
            from openwakeword.utils import download_models
            download_models([model_name])
            oww = OWWModel(wakeword_models=[model_name], inference_framework="onnx")
            logger.info("OpenWakeWord model '%s' downloaded and loaded.", model_name)
        except Exception as e2:
            logger.error("OpenWakeWord model download/load failed: %s", e2)
            _thread_ready.set()
            return

    try:
        import pyaudio as _pyaudio
        RATE  = 16000
        CHUNK = 1280  # 80 ms at 16 kHz — OWW's required frame size
        pa     = _pyaudio.PyAudio()
        stream = pa.open(
            format=_pyaudio.paInt16, channels=1, rate=RATE,
            input=True, frames_per_buffer=CHUNK,
        )
    except Exception as e:
        logger.error("OpenWakeWord: could not open mic: %s", e)
        _thread_ready.set()
        return

    logger.info(
        "OpenWakeWord listener running (model: %s, threshold: %.2f).",
        model_name, _oww_threshold,
    )
    _thread_ready.set()

    _prev_tts_speaking = False
    _tts_speech_start  = 0.0

    try:
        while not _shutdown_event.is_set():
            try:
                data = stream.read(CHUNK, exception_on_overflow=False)
                audio_np = _np.frombuffer(data, dtype=_np.int16)

                # Echo-window gate: ignore OWW for the first _TTS_ECHO_WINDOW_S after TTS
                # starts (prevents self-trigger from Jarvis's own voice).
                # After that window, allow detection so mid-speech interruption works.
                try:
                    from .tts import is_speaking as _tts_speaking
                    tts_now = _tts_speaking.is_set()
                    if tts_now and not _prev_tts_speaking:
                        _tts_speech_start = time.time()
                    _prev_tts_speaking = tts_now
                    if tts_now and (time.time() - _tts_speech_start) < _TTS_ECHO_WINDOW_S:
                        oww.reset()
                        continue
                except Exception:
                    _prev_tts_speaking = False

                oww.predict(audio_np)
                for scores in oww.prediction_buffer.values():
                    score = list(scores)[-1]
                    if score > 0.1:
                        logger.debug("OWW score: %.3f (threshold: %.2f)", score, _oww_threshold)
                    if score >= _oww_threshold:
                        logger.info("OpenWakeWord detected.")
                        oww.reset()
                        _trigger_wake()
                        while _wake_event.is_set() and not _shutdown_event.is_set():
                            time.sleep(0.05)
                        break
            except Exception as e:
                logger.error("OpenWakeWord read error: %s — retrying in 2s", e)
                time.sleep(2.0)
    except Exception as e:
        logger.error("OpenWakeWord thread fatal: %s", e)
    finally:
        try:
            stream.stop_stream()
            stream.close()
            pa.terminate()
        except Exception:
            pass
        _thread_ready.set()
        if not _shutdown_event.is_set():
            _trigger_watchdog_restart()


def start_background_listener():
    """
    Call this ONCE at startup from main.py before the main loop.
    Uses OpenWakeWord (primary, no API key needed); falls back to Porcupine
    only if PICOVOICE_ACCESS_KEY is set and pvporcupine/pvrecorder are installed.
    Also starts the sensitivity-decay background thread.
    Can also be called by the watchdog to restart after a crash.
    """
    global _started
    if not _enabled:
        _thread_ready.set()
        return

    if _started:
        return

    # Start sensitivity decay regardless of which engine is used
    threading.Thread(
        target=_sensitivity_decay_thread, daemon=True, name="sensitivity-decay"
    ).start()

    has_oww = False
    try:
        import openwakeword  # noqa: F401
        has_oww = True
    except ImportError:
        pass

    _started = True

    if has_oww:
        threading.Thread(target=_run_openwakeword, daemon=True, name="wake-word-oww").start()
    else:
        logger.error("No wake word engine available. Run: pip install openwakeword")
        _thread_ready.set()
        return

    # Keyboard hotkey fallback: Ctrl+Space triggers wake without voice
    try:
        import keyboard as _kb
        _kb.add_hotkey("ctrl+space", _trigger_wake, suppress=False)
        logger.info("Keyboard fallback ready: press Ctrl+Space to wake Jarvis.")
    except Exception as _ke:
        logger.debug("Keyboard hotkey not available: %s", _ke)

    if not _thread_ready.wait(timeout=10):
        logger.warning("Wake word thread did not become ready in time.")


def wait_for_wake_word():
    """
    Block until 'Jarvis' is spoken.

    Because Porcupine runs in a persistent background thread that reads from
    the mic INPUT, this fires even while music is playing through the speakers.
    Mic input and speaker output are separate audio streams on Windows.

    Returns immediately if wake word is disabled.

    If wake word was detected while Jarvis was speaking (mid-speech interruption),
    returns immediately without playing any follow-up — go straight to listen.
    """
    if not _enabled:
        return

    model_name = cfg.get("wake_word", "oww_model", default="hey_jarvis")
    print(f"\nSleeping... say '{model_name.replace('_', ' ')}' to wake me.")
    _wake_event.wait()
    _wake_event.clear()


def shutdown_listener():
    """Graceful shutdown alias — stops the wake word listener."""
    _shutdown_event.set()
    _wake_event.set()  # Unblock any waiting thread
    logger.info("Wake word listener shutdown requested.")


def notify_shutdown():
    """Backward-compatible alias for shutdown_listener."""
    shutdown_listener()


def bump_oww_threshold(delta: float = 0.05) -> None:
    """Raise OWW threshold by delta (clamped to [0.1, 0.99]) to reduce false wakes.
    Higher threshold = stricter = fewer triggers. Called by false-wake tracker."""
    global _oww_threshold
    _oww_threshold = min(0.99, _oww_threshold + delta)
    logger.warning("OWW threshold raised to %.2f (false wake mitigation)", _oww_threshold)
