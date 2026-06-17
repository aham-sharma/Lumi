"""
jarvis/main.py - Production-ready Jarvis Voice Assistant

Behaviour:
  - Wake word listens at ALL times in background (even during music)
  - On wake: says "Yes Sir" + beep + listens
  - WAKE WORD INTERRUPTION: if Jarvis is speaking and "Jarvis" is detected,
    speech stops immediately and we go straight into listen mode
  - Waits up to 2 seconds for speech (listen_timeout in config)
  - If nothing heard: goes back to sleep silently
  - If command heard: executes and stays awake for follow-up
  - After 2 consecutive empty listens: goes back to sleep
  - "go to sleep" / "that's all": sleep immediately
  - "goodbye Jarvis" / "exit Jarvis": SHUTS DOWN completely
  - speak() lock prevents two things talking at once
  - Music pauses while listening, resumes after every response
  - STT: Groq Whisper Large v3 Turbo (~200ms transcription)
  - AI:  Google Gemini 2.0 Flash (primary) with Ollama fallback
  - Streaming responses: Jarvis starts speaking within ~500ms of AI starting

Production Features:
  - Graceful shutdown with signal handling
  - Structured logging with rotation
  - Health monitoring and metrics
  - Plugin health checks
  - Automatic retry with exponential backoff
  - Circuit breaker pattern for external APIs
  - Memory usage monitoring
  - Proactive notifications (CPU, battery, calendar, morning greeting)
  - Screen awareness (active window context injected into prompts)
  - Health check on startup

Run: python -m jarvis.main
"""
from __future__ import annotations

import atexit
import logging
import logging.handlers
import os
import re
import signal
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

# Load env before any other imports
load_dotenv()

from jarvis.core.config import LOG_MAX_BYTES, LOG_BACKUP_COUNT

# ── Configuration ──────────────────────────────────────────────────────────────
VERSION = "2.0.0"
_SHUTDOWN_EVENT = threading.Event()
_screen_monitor = None  # ScreenMonitor instance; started after plugins load

# ── Structured Logging Setup ───────────────────────────────────────────────────
def _is_writable_log_target(target: Path) -> bool:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8"):
            pass
        return True
    except Exception:
        return False


def _setup_logging() -> logging.Logger:
    """Configure structured logging with rotation."""
    temp_log_file = Path(tempfile.gettempdir()) / "jarvis.log"
    default_log_file = temp_log_file
    log_file = Path(os.getenv("JARVIS_LOG", str(default_log_file))).expanduser()
    legacy_default_log_file = Path("~/jarvis.log").expanduser()

    # Root logger configuration
    logger = logging.getLogger("jarvis")
    logger.setLevel(logging.DEBUG if os.getenv("JARVIS_DEBUG") else logging.INFO)
    logger.handlers = []  # Clear existing

    # Formatter with structured data
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Console handler
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(formatter)
    logger.addHandler(console)

    # Rotating file handler (configurable via LOG_MAX_BYTES / LOG_BACKUP_COUNT)
    def _add_file_handler(target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            str(target),
            maxBytes=LOG_MAX_BYTES,
            backupCount=LOG_BACKUP_COUNT,
            encoding="utf-8"
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    failures: list[tuple[Path, Exception]] = []
    candidates = [log_file]
    if default_log_file not in candidates:
        candidates.append(default_log_file)
    if temp_log_file not in candidates:
        candidates.append(temp_log_file)
    if log_file in {default_log_file, legacy_default_log_file} and not _is_writable_log_target(log_file):
        candidates = [temp_log_file]
    if "JARVIS_LOG" not in os.environ:
        candidates = [
            candidate
            for candidate in candidates
            if candidate == temp_log_file or _is_writable_log_target(candidate)
        ] or [temp_log_file]

    selected_log_file: Path | None = None
    for candidate in candidates:
        try:
            _add_file_handler(candidate)
            selected_log_file = candidate
            break
        except Exception as e:
            failures.append((candidate, e))

    if selected_log_file is None and failures:
        logger.warning("File logging disabled: %s", failures[-1][1])
    elif failures:
        failed_path, failed_error = failures[0]
        logger.info(
            "Using fallback log path %s after %s was unavailable (%s).",
            selected_log_file,
            failed_path,
            failed_error,
        )

    # Reduce noise from third-party libraries
    for noisy in ["comtypes", "httpx", "httpcore", "torch", "urllib3", "asyncio"]:
        logging.getLogger(noisy).setLevel(logging.WARNING)

    return logger


logger = _setup_logging()
main_logger = logger.getChild("main")

# ── Core ───────────────────────────────────────────────────────────────────────
from jarvis.core.config    import (cfg, SESSION_RESUME_WINDOW_S, DAILY_RESTART_UPTIME_S,
                                    MIN_FREE_DISK_BYTES, WIFI_WATCHDOG_INTERVAL_S,
                                    DISPLAY_TIMEOUT_S, CPU_GOVERNOR, WATCHDOG_TIMEOUT_S)
_HEALTH_CHECK_INTERVAL = cfg.get("system", "health_check_interval_seconds", default=300)  # seconds
from jarvis.core.bootstrap import PLUGIN_SPECS, load_plugins, validate_plugin_names
from jarvis.core.state     import state
from jarvis.core.tts       import consume_interrupted, speak
from jarvis.core.stt       import listen, calibrate_ambient, validate_input, maybe_recalibrate, nudge_energy_down
from jarvis.core.wake_word import wait_for_wake_word, start_background_listener, shutdown_listener
from jarvis.core.session   import SessionPhase, voice_session
from jarvis.core           import ai

# ── New core modules ───────────────────────────────────────────────────────────
from jarvis.core.context   import start_context_monitor, stop_context_monitor, get_current_context, screen_context_available
from jarvis.core.proactive import start_proactive_monitor, stop_proactive_monitor
from jarvis.core.health    import run_health_checks, print_health_report, get_problems_speech
from jarvis.core.history   import clear_history

# ── Plugins ────────────────────────────────────────────────────────────────────

_EMPTY_LIMIT = 2

# Shutdown phrases — exits the whole program
_SHUTDOWN_PHRASES = [
    "goodbye jarvis", "shut down jarvis",
    "exit jarvis", "bye jarvis",
    "turn off jarvis", "shutdown jarvis",
]

# Sleep phrases — goes back to wake word, does NOT exit
_SLEEP_PHRASES = [
    "go to sleep", "stop listening",
    "sleep now", "that's all", "thats all",
    "nevermind", "never mind", "go back to sleep",
]

# Exact-match interrupt words — only match when the ENTIRE transcript is one of these.
# Separate from _SLEEP_PHRASES to avoid matching "stop the music" as a stop command.
_INTERRUPT_EXACT: frozenset[str] = frozenset({"stop", "cancel", "shut up", "shh", "quiet", "pause"})

# Wake acknowledgement variants — randomly chosen so Jarvis doesn't sound like a bot.
_WAKE_RESPONSES: list[str] = ["Yes?", "Listening.", "Go ahead.", "Yes, sir."]


# ── Health Metrics ─────────────────────────────────────────────────────────────
@dataclass
class HealthMetrics:
    """Track system health metrics."""
    start_time: float = field(default_factory=time.time)
    commands_processed: int = 0
    commands_failed: int = 0
    api_calls: dict[str, int] = field(default_factory=dict)
    last_error: str = ""
    error_count: int = 0
    memory_usage_mb: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False, compare=False)

    def record_command(self, success: bool = True):
        with self._lock:
            if success:
                self.commands_processed += 1
            else:
                self.commands_failed += 1

    def record_api_call(self, service: str):
        with self._lock:
            self.api_calls[service] = self.api_calls.get(service, 0) + 1

    def record_error(self, error: str):
        with self._lock:
            self.last_error = error
            self.error_count += 1

    def update_memory(self):
        try:
            import psutil
            process = psutil.Process()
            with self._lock:
                self.memory_usage_mb = process.memory_info().rss / 1024 / 1024
        except Exception:
            pass

    def get_uptime_seconds(self) -> float:
        return time.time() - self.start_time

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "commands_processed": self.commands_processed,
                "commands_failed": self.commands_failed,
                "memory_usage_mb": self.memory_usage_mb,
                "error_count": self.error_count,
            }


_metrics = HealthMetrics()


# ── Signal Handling ────────────────────────────────────────────────────────────
def _signal_handler(signum: int, frame: Any):
    """Handle shutdown signals gracefully.
    FIX: Use SystemExit instead of sys.exit(0) so cleanup handlers run.
    """
    sig_name = signal.Signals(signum).name
    main_logger.info(f"Received {sig_name}, initiating graceful shutdown...")
    _SHUTDOWN_EVENT.set()
    voice_session.mark_shutting_down()
    try:
        shutdown_listener()
    except Exception:
        pass
    raise SystemExit(0)


# Register signal handlers
signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)
if hasattr(signal, 'SIGHUP'):
    signal.signal(signal.SIGHUP, _signal_handler)


# ── Plugin Health Check ────────────────────────────────────────────────────────
def _plugin_health_check(instances: list) -> dict[str, bool]:
    """Check health of all loaded plugins."""
    health = {}
    for inst in instances:
        try:
            _ = inst.name
            health[inst.name] = True
        except Exception as e:
            health[inst.name] = False
            main_logger.error(f"Plugin {inst.name} health check failed: {e}")
    return health


# ── ntfy inbound command listener ────────────────────────────────────────────
_NTFY_REPLY_TITLE = "Jarvis"  # Jarvis tags its own replies with this title so the listener skips them

def _run_ntfy_listener() -> None:
    """Background thread: subscribe to ntfy_topic, run user messages through AI silently, reply on same topic.
    Jarvis tags its replies with Title='Jarvis' so it ignores its own messages.
    """
    import json as _json
    import urllib.request as _req
    import urllib.error as _uerr

    topic = cfg.get("notifications", "ntfy_topic", default="")
    if not topic:
        main_logger.info("[ntfy] ntfy_topic not set — remote commands disabled.")
        return

    url = f"https://ntfy.sh/{topic}/json"
    main_logger.info("[ntfy] Listening for remote commands on topic '%s'", topic)

    def _ntfy_reply(message: str) -> None:
        try:
            data = message.encode("utf-8")
            r = _req.Request(
                f"https://ntfy.sh/{topic}",
                data=data,
                headers={"Title": _NTFY_REPLY_TITLE, "Priority": "default"},
                method="POST",
            )
            _req.urlopen(r, timeout=10)
        except Exception as e:
            main_logger.warning("[ntfy] Reply failed: %s", e)

    while not _SHUTDOWN_EVENT.is_set():
        try:
            request = _req.Request(url, headers={"User-Agent": "Jarvis/1.0"})
            with _req.urlopen(request, timeout=90) as resp:
                for raw_line in resp:
                    if _SHUTDOWN_EVENT.is_set():
                        break
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        event = _json.loads(line)
                    except _json.JSONDecodeError:
                        continue
                    if event.get("event") != "message":
                        continue
                    # Skip Jarvis's own replies (identified by title)
                    if event.get("title", "") == _NTFY_REPLY_TITLE:
                        continue
                    text = event.get("message", "").strip()
                    if not text:
                        continue
                    main_logger.info("[ntfy] Remote command: %s", text[:80])
                    try:
                        from jarvis.core import ai
                        response = ai.ask(text)
                        _ntfy_reply(response or "Done.")
                    except Exception as e:
                        main_logger.error("[ntfy] Command error: %s", e)
                        _ntfy_reply(f"Error: {e}"[:200])
        except _uerr.URLError as e:
            if _SHUTDOWN_EVENT.is_set():
                break
            main_logger.warning("[ntfy] Connection lost (%s), reconnecting in 10s...", e)
            _SHUTDOWN_EVENT.wait(10)
        except Exception as e:
            if _SHUTDOWN_EVENT.is_set():
                break
            main_logger.warning("[ntfy] Listener error (%s), reconnecting in 10s...", e)
            _SHUTDOWN_EVENT.wait(10)

    main_logger.info("[ntfy] Listener thread stopped.")


# ── Metrics Reporter ───────────────────────────────────────────────────────────
def _metrics_reporter():
    """Periodically log health metrics."""
    while not _SHUTDOWN_EVENT.is_set():
        try:
            time.sleep(_HEALTH_CHECK_INTERVAL)
            if _SHUTDOWN_EVENT.is_set():
                break

            _metrics.update_memory()
            snap = _metrics.snapshot()
            uptime = _metrics.get_uptime_seconds()
            backend = ai.get_active_backend() if hasattr(ai, "get_active_backend") else "?"

            main_logger.info(
                f"Health | Uptime: {uptime/3600:.1f}h | "
                f"Commands: {snap['commands_processed']} OK, {snap['commands_failed']} Failed | "
                f"Memory: {snap['memory_usage_mb']:.1f}MB | "
                f"AI Backend: {backend} | "
                f"Errors: {snap['error_count']}"
            )
        except Exception as e:
            main_logger.warning(f"Metrics reporter error: {e}")


# ── Memory watchdog ────────────────────────────────────────────────────────────
def _memory_watchdog():
    """Every 5min: log WARNING if RAM >80%, gc.collect() + flush state if >90%."""
    import gc as _gc
    try:
        import psutil as _psutil
    except ImportError:
        main_logger.warning("psutil not installed — memory watchdog disabled.")
        return
    while not _SHUTDOWN_EVENT.is_set():
        _SHUTDOWN_EVENT.wait(timeout=300)
        if _SHUTDOWN_EVENT.is_set():
            break
        try:
            pct = _psutil.virtual_memory().percent
            if pct >= 90:
                main_logger.critical("Memory at %.1f%% — running gc.collect() + state flush", pct)
                _gc.collect()
                try:
                    state.truncate_history(10)
                except Exception:
                    pass
            elif pct >= 80:
                main_logger.warning("Memory at %.1f%%", pct)
        except Exception as e:
            main_logger.warning("Memory watchdog error: %s", e)


# ── Software watchdog ──────────────────────────────────────────────────────────
LAST_HEARTBEAT: float = time.time()
TOOL_RUNNING: bool = False  # True while any plugin/tool call is executing — guards watchdog
_HEARTBEAT_LOCK = threading.Lock()

def _update_heartbeat():
    global LAST_HEARTBEAT
    with _HEARTBEAT_LOCK:
        LAST_HEARTBEAT = time.time()

def _software_watchdog():
    """Check heartbeat every 10s. Gap >WATCHDOG_TIMEOUT_S in active phases AND NOT TOOL_RUNNING → self-restart.
    Heartbeat is intentionally not updated during wait_for_wake_word() (idle sleep),
    so skip the check when the session is sleeping/waiting to avoid a false restart.
    TOOL_RUNNING flag prevents false-firing during legitimate long plugin/tool calls."""
    while not _SHUTDOWN_EVENT.is_set():
        _SHUTDOWN_EVENT.wait(timeout=10)
        if _SHUTDOWN_EVENT.is_set():
            break
        # Skip check (and reset heartbeat) while sleeping — wake_event.wait() blocks freely
        try:
            from jarvis.core.session import voice_session, SessionPhase
            phase = voice_session.snapshot().phase
            if phase in {SessionPhase.SLEEPING, SessionPhase.WAITING_WAKE}:
                _update_heartbeat()
                continue
        except Exception:
            pass
        with _HEARTBEAT_LOCK:
            age = time.time() - LAST_HEARTBEAT
        if age > WATCHDOG_TIMEOUT_S and not TOOL_RUNNING:
            main_logger.critical("Heartbeat gap %.1fs >%ds — self-restarting", age, WATCHDOG_TIMEOUT_S)
            try:
                speak("Restarting to recover from a hang.")
            except Exception:
                pass
            import subprocess as _sp
            import os as _os
            try:
                _sp.Popen([sys.executable, '-m', 'jarvis.main'])
            except Exception as _e:
                main_logger.error("Restart spawn failed: %s", _e)
            _os._exit(1)


# ── WiFi watchdog ───────────────────────────────────────────────────────────────
def _wifi_watchdog():
    """Every WIFI_WATCHDOG_INTERVAL_S: DNS check → wpa_cli reconnect on fail (max 3)."""
    import subprocess as _sp
    import socket as _sock
    failures = 0
    while not _SHUTDOWN_EVENT.is_set():
        _SHUTDOWN_EVENT.wait(timeout=WIFI_WATCHDOG_INTERVAL_S)
        if _SHUTDOWN_EVENT.is_set():
            break
        try:
            _sock.setdefaulttimeout(2)
            _sock.getaddrinfo("generativelanguage.googleapis.com", 443)
            failures = 0
            state.set_internet_available(True)
        except OSError:
            failures += 1
            state.set_internet_available(False)
            main_logger.warning("WiFi watchdog: DNS check failed (attempt %d)", failures)
            if failures <= 3:
                import platform as _platform
                if _platform.system() == "Linux":
                    try:
                        _sp.run(["wpa_cli", "reconnect"], capture_output=True, timeout=5)
                        main_logger.info("WiFi watchdog: wpa_cli reconnect issued")
                    except Exception as e:
                        main_logger.warning("WiFi watchdog: wpa_cli failed: %s", e)
            else:
                try:
                    speak("Warning: WiFi connection is unavailable.")
                except Exception:
                    pass


# ── Disk space monitor ─────────────────────────────────────────────────────────
def _check_disk_space() -> bool:
    """Returns True if disk OK, False + speaks warning if low."""
    try:
        import shutil as _shutil
        free = _shutil.disk_usage("/").free
        if free < MIN_FREE_DISK_BYTES:
            msg = f"Warning: only {free // 1_000_000} megabytes of disk space remaining."
            main_logger.critical("Disk space critical: %d bytes free", free)
            try:
                speak(msg)
            except Exception:
                pass
            return False
    except Exception as e:
        main_logger.warning("Disk check error: %s", e)
    return True


def _disk_monitor():
    """Check disk space every 60 minutes."""
    while not _SHUTDOWN_EVENT.is_set():
        _SHUTDOWN_EVENT.wait(timeout=3600)
        if _SHUTDOWN_EVENT.is_set():
            break
        _check_disk_space()


# ── Display timeout ─────────────────────────────────────────────────────────────
_last_activity: float = time.time()
_display_on: bool = True
_display_lock = threading.Lock()

def touch_activity():
    global _last_activity
    needs_on = False
    with _display_lock:
        _last_activity = time.time()
        if not _display_on:
            needs_on = True
    if needs_on:
        _set_display(True)

def _set_display(on: bool):
    global _display_on
    import subprocess as _sp
    try:
        _sp.run(["vcgencmd", "display_power", "1" if on else "0"], capture_output=True, timeout=3)
        _display_on = on
    except Exception:
        pass

def _display_timeout_monitor():
    while not _SHUTDOWN_EVENT.is_set():
        _SHUTDOWN_EVENT.wait(timeout=30)
        if _SHUTDOWN_EVENT.is_set():
            break
        should_off = False
        with _display_lock:
            idle = time.time() - _last_activity
            if idle > DISPLAY_TIMEOUT_S and _display_on:
                should_off = True
        if should_off:
            _set_display(False)


# ── Systemd watchdog ───────────────────────────────────────────────────────────
def _systemd_watchdog():
    """Notify systemd watchdog every 10s (WatchdogSec=30 in jarvis.service)."""
    while not _SHUTDOWN_EVENT.is_set():
        try:
            import systemd.daemon
            systemd.daemon.notify("WATCHDOG=1")
        except ImportError:
            pass  # Not running under systemd or package not installed
        except Exception:
            pass
        _SHUTDOWN_EVENT.wait(timeout=10)


# ── Error → spoken response map ────────────────────────────────────────────────
_ERROR_SPEECH_MAP: dict[str, str] = {
    "whisper timeout":    "I didn't catch that, could you repeat?",
    "groq timeout":       "I didn't catch that, could you repeat?",
    "gemini timeout":     "I'm thinking slowly right now, one moment.",
    "plugin crash":       "I had trouble with that, please try again.",
    "offline":            "I'm not connected right now.",
    "connection":         "I'm not connected right now.",
}

def _error_to_speech(exc: Exception) -> str:
    msg = str(exc).lower()
    for key, phrase in _ERROR_SPEECH_MAP.items():
        if key in msg:
            return phrase
    return "I encountered an error. Please try again."


# ── Banner ─────────────────────────────────────────────────────────────────────
def _banner(memory_plugin, instances: list):
    """Display startup banner with system status."""
    groq_ready = state.has("groq_stt")
    groq_key   = bool(os.getenv("GROQ_API_KEY"))
    gemini_key = bool(os.getenv("GEMINI_API_KEY"))
    groq_model = cfg.get("stt", "groq_model", default="whisper-large-v3-turbo")
    ai_model   = cfg.get("ai", "model", default="gemini-2.5-flash")
    wake       = cfg.get("wake_word", "enabled", default=True)

    plugin_health = _plugin_health_check(instances)
    loaded_count = sum(1 for v in plugin_health.values() if v)
    total_count = len(plugin_health)

    print("\n" + "=" * 62)
    print("        J A R V I S   A I   A S S I S T A N T")
    print(f"        Version {VERSION} | Production Mode")
    print("=" * 62)
    tts_engine = cfg.get("tts", "engine", default="kokoro")
    if tts_engine == "kokoro" and state.has("kokoro_tts"):
        tts_label = f"Kokoro (local, ~100ms)"
    elif tts_engine == "kokoro" and state.has("edge_tts"):
        tts_label = f"Edge TTS (cloud, ~500ms)"
    elif tts_engine == "edge" and state.has("edge_tts"):
        tts_label = f"Edge TTS ({cfg.get('tts','edge_voice')})"
    else:
        tts_label = "pyttsx3 (offline)"
    print(f"  TTS            {tts_label}")
    print(f"  STT            {'Groq (' + groq_model + ')' if groq_ready else 'Google STT fallback'}")
    print(f"  Groq API       {'Connected' if groq_key else 'MISSING — add GROQ_API_KEY to .env'}")
    active_be = ai.get_active_backend() if hasattr(ai, "get_active_backend") else "?"
    print(f"  AI Model       {active_be.upper()} ({ai_model})")
    print(f"  Gemini API     {'Connected' if gemini_key else 'Not configured'}")
    oww_model = cfg.get("wake_word", "oww_model", default="hey_jarvis").replace("_", " ")
    print(f"  Wake Word      {'Enabled - say ' + oww_model if wake else 'Disabled'}")
    print(f"  Weather        {'Ready' if cfg.get_env('OPENWEATHER_API_KEY') else 'Set OPENWEATHER_API_KEY'}")
    print(f"  Music          {'yt-dlp ready' if state.has('ytdlp') else 'pip install yt-dlp'}")
    print(f"  News           {'Ready' if os.getenv('NEWS_API_KEY') else 'Set NEWS_API_KEY'}")
    print(f"  Memory         {'SQLite DB ready' if memory_plugin else 'Disabled'}")
    print(f"  Screen Context {'Active' if screen_context_available() else 'pip install pygetwindow'}")
    print(f"  Plugins        {loaded_count}/{total_count} loaded")
    print("=" * 62)
    print("  Say 'Jarvis' to wake  |  'go to sleep' to sleep")
    print("  'goodbye Jarvis' to shut down completely")
    print("=" * 62 + "\n")


# ── Graceful Shutdown ────────────────────────────────────────────────────────────
def _shutdown(instances: list, user_name: str, exit_code: int = 0):
    """Perform graceful shutdown."""
    main_logger.info("Initiating shutdown sequence...")

    # Save session before anything else
    try:
        ai.save_session()
    except Exception as e:
        main_logger.warning("Session save error: %s", e)

    # Log API counters
    try:
        main_logger.info("API call totals on shutdown: %s", ai.API_COUNTS)
    except Exception:
        pass

    # Signal shutdown
    _SHUTDOWN_EVENT.set()
    voice_session.mark_shutting_down()

    # FIX: Stop wake word listener
    try:
        shutdown_listener()
    except Exception:
        pass

    # Set LED to offline
    try:
        from jarvis.core.led import set_mode, LedMode
        set_mode(LedMode.OFF)
    except Exception:
        pass

    # Stop background monitors
    try:
        if _screen_monitor is not None:
            _screen_monitor.stop()
    except Exception:
        pass
    try:
        stop_context_monitor()
        stop_proactive_monitor()
    except Exception:
        pass

    try:
        ai.stop_gemini_recovery_monitor()
    except Exception:
        pass

    # Speak goodbye
    try:
        speak(f"Shutting down. Goodbye, {user_name}.")
    except Exception as e:
        main_logger.error(f"Error during shutdown speech: {e}")

    # Shutdown plugins
    for inst in instances:
        try:
            inst.shutdown()
            main_logger.debug(f"Plugin {inst.name} shut down")
        except Exception as e:
            main_logger.warning(f"Error shutting down plugin {inst.name}: {e}")

    # Log final metrics
    main_logger.info(
        f"Shutdown complete. Processed {_metrics.commands_processed} commands, "
        f"{_metrics.error_count} errors. Uptime: {_metrics.get_uptime_seconds()/3600:.1f}h"
    )

    raise SystemExit(exit_code)


# ── Command Processor ──────────────────────────────────────────────────────────
def _process_command(
    user_input: str,
    user_name: str,
    instances: list
) -> bool:
    """
    Process a single command.
    Returns True if should continue listening, False if should sleep.
    """
    global TOOL_RUNNING
    lower = user_input.strip().lower()

    # Check shutdown phrases — word-boundary match to avoid "goodbye jarvis is funny" triggering
    if any(re.search(r'\b' + re.escape(p) + r'\b', lower) for p in _SHUTDOWN_PHRASES):
        _shutdown(instances, user_name)
        return False

    # Check sleep phrases — only trigger when the phrase dominates the utterance
    # (prevents "open that's all for me" from sleeping)
    def _sleep_phrase_match(text: str) -> bool:
        for p in _SLEEP_PHRASES:
            if re.search(r'\b' + re.escape(p) + r'\b', text):
                # Only sleep if the phrase is at least half the words spoken
                if len(p.split()) >= len(text.split()) / 2:
                    return True
        return False

    if lower in _INTERRUPT_EXACT or _sleep_phrase_match(lower):
        voice_session.mark_processing()
        speak(f"Going to sleep, {user_name}.")
        voice_session.mark_sleeping()
        return False

    # Process with AI — streaming handle inside ai.ask() handles speaking
    try:
        voice_session.mark_processing()
        # FIX: LED mode during processing
        try:
            from jarvis.core.led import set_mode, LedMode
            set_mode(LedMode.PROCESSING)
        except Exception:
            pass

        # FIX: Processing watchdog — say "just a moment" if AI takes >3s
        ack_timer = threading.Timer(
            cfg.get("system", "processing_ack_delay_seconds", default=1.5),
            lambda: speak("Just a moment...") if not state.response_started.is_set() else None,
        )
        ack_timer.daemon = True
        state.response_started.clear()
        ack_timer.start()

        TOOL_RUNNING = True
        _hb_stop = threading.Event()

        def _hb_worker():
            while not _hb_stop.wait(timeout=10):
                _update_heartbeat()

        _hb_thread = threading.Thread(target=_hb_worker, daemon=True, name="tool-hb")
        _hb_thread.start()
        try:
            ai.ask(user_input)
        finally:
            TOOL_RUNNING = False
            _hb_stop.set()
            ack_timer.cancel()
            state.response_started.set()

        _metrics.record_command(success=True)

        # FIX: LED back to idle
        try:
            from jarvis.core.led import set_mode, LedMode
            set_mode(LedMode.IDLE)
        except Exception:
            pass

        return True
    except Exception as e:
        main_logger.error(f"AI error: {e}")
        _metrics.record_command(success=False)
        _metrics.record_error(str(e))
        # FIX: LED error flash
        try:
            from jarvis.core.led import set_mode, LedMode
            set_mode(LedMode.ERROR)
        except Exception:
            pass
        speak("Sorry, I ran into an issue. Please try again.")
        voice_session.reset_follow_up()
        return True


def _acknowledge_activation(user_name: str) -> None:
    """Speak the normal wake acknowledgement before listening — randomly varied."""
    import random
    voice_session.set_phase(SessionPhase.ACKNOWLEDGING)
    speak(random.choice(_WAKE_RESPONSES))
    voice_session.reset_follow_up()


def _resume_after_interruption(user_name: str) -> bool:
    """Consume a wake-word interruption and return to the normal listen flow."""
    if not consume_interrupted():
        return False
    voice_session.mark_awake(interrupted=False)
    _acknowledge_activation(user_name)
    return True


def _activate_voice_session(user_name: str, wake_enabled: bool) -> bool:
    """Wait for activation and handle the initial acknowledgement."""
    if wake_enabled:
        voice_session.mark_waiting_for_wake()
        wait_for_wake_word()
        if _SHUTDOWN_EVENT.is_set():
            return False
    else:
        voice_session.mark_awake(interrupted=False)

    consume_interrupted()
    voice_session.mark_awake(interrupted=False)
    _acknowledge_activation(user_name)
    return True


def _run_followup_session(user_name: str, instances: list) -> None:
    """Listen for commands until the session naturally returns to sleep."""
    # FIX Bug 7: When user is silent, retry listen up to followup_retries before sleeping
    followup_retries = cfg.get("wake_word", "followup_retries", default=2)
    silence_count = 0

    while not _SHUTDOWN_EVENT.is_set():
        _update_heartbeat()
        voice_session.mark_listening()
        user_input = listen()

        if not user_input:
            silence_count += 1
            if silence_count >= followup_retries:
                print("\nNo input. Going back to sleep.")
                voice_session.mark_sleeping()
                # Safe to recalibrate now — session is ending, no retry will race
                try:
                    maybe_recalibrate(was_silent=True)
                except Exception:
                    pass
                return
            # Retry listening without waiting — user may still speak
            continue

        silence_count = 0  # Reset on valid input

        voice_session.mark_processing()
        is_valid, reason = validate_input(user_input)
        if not is_valid:
            main_logger.debug(f"Input rejected: {reason} | raw: {user_input[:60]}")
            nudge_energy_down()
            voice_session.reset_follow_up()
            continue

        print(f"\nYou: {user_input}")

        should_continue = _process_command(user_input, user_name, instances)
        if _resume_after_interruption(user_name):
            continue
        if not should_continue:
            voice_session.mark_sleeping()
            return

        voice_session.reset_follow_up()


# ── Time of day greeting ───────────────────────────────────────────────────────
def _time_of_day() -> str:
    """Return a time-appropriate greeting word."""
    import datetime
    hour = datetime.datetime.now().hour
    if hour < 12:
        return "Good morning"
    elif hour < 17:
        return "Good afternoon"
    elif hour < 21:
        return "Good evening"
    return "Hello"


# ── Runtime Monitor ────────────────────────────────────────────────────────────
def _runtime_monitor():
    """Background thread that periodically checks internet, temperature, and disk."""
    interval = cfg.get("system", "health_check_interval_seconds", default=120)
    min_disk = cfg.get("system", "min_disk_free_mb", default=500)
    while not _SHUTDOWN_EVENT.is_set():
        try:
            time.sleep(interval)
            if _SHUTDOWN_EVENT.is_set():
                break

            # Check internet via DNS lookup (no ping required)
            try:
                from jarvis.core import ai as _ai_mod
                online = _ai_mod.check_gemini_reachable()
                state.set_internet_available(online)
            except Exception:
                pass

            # Check CPU temperature
            try:
                from jarvis.core.system_status import get_cpu_temperature_c
                temp = get_cpu_temperature_c()
                if temp is not None:
                    state.set_cpu_temperature(temp)
                    # LED warning if overheating
                    if temp > 75:
                        try:
                            from jarvis.core.led import set_mode, LedMode
                            set_mode(LedMode.HOT)
                        except Exception:
                            pass
            except Exception:
                pass

            # Check disk space
            try:
                from jarvis.core.system_status import get_disk_free_mb
                disk_free = get_disk_free_mb()
                state.set_disk_free_mb(disk_free)
                if disk_free < min_disk:
                    main_logger.warning("Low disk space: %dMB free (threshold: %dMB)", disk_free, min_disk)
            except Exception:
                pass

            # Periodic GC
            state.maybe_collect_garbage()

        except Exception as e:
            main_logger.warning("Runtime monitor error: %s", e)


# ── Audio device detection ─────────────────────────────────────────────────────
def _detect_audio_devices():
    """Detect and log available audio devices at startup."""
    try:
        from jarvis.core.audio import find_input_device_index, find_output_device_name
        input_idx = find_input_device_index()
        output_name = find_output_device_name()
        if input_idx is not None:
            main_logger.info("Audio input device index: %d", input_idx)
        if output_name:
            main_logger.info("Audio output device: %s", output_name)
    except Exception as e:
        main_logger.debug("Audio device detection: %s", e)


# ── Main ───────────────────────────────────────────────────────────────────────
def main():
    """Main entry point."""
    _boot_start = time.time()
    state.set_status("starting")

    # ── Boot: CPU governor ────────────────────────────────────────────────────
    _t = time.time()
    try:
        import subprocess as _sp
        _sp.run(["cpufreq-set", "-g", CPU_GOVERNOR], capture_output=True, timeout=5)
        main_logger.info("[BOOT] CPU governor set to %s", CPU_GOVERNOR)
    except FileNotFoundError:
        main_logger.warning("[BOOT] cpufreq-set not found (pip install cpufrequtils or sudo apt install cpufrequtils)")
    except Exception as e:
        main_logger.warning("[BOOT] cpufreq-set failed: %s", e)
    main_logger.info("[BOOT] config in %.2fs", time.time() - _t)

    # ── Boot: LED startup animation ───────────────────────────────────────────
    _t = time.time()
    try:
        from jarvis.core.led import start as led_start, set_mode, LedMode
        led_start()
        set_mode(LedMode.STARTUP)
    except Exception:
        pass
    main_logger.info("[BOOT] LED in %.2fs", time.time() - _t)

    api_key = cfg.get_env("GEMINI_API_KEY")
    if not api_key:
        print("\n[NOTE] GEMINI_API_KEY not set — will try Ollama only.")
        print("       For local LLM (fastest): install Ollama from ollama.com")
        print("       Then run: ollama pull deepseek-r1:14b\n")

    for issue in cfg.validate():
        main_logger.warning("Config warning: %s", issue)

    # ── Boot: Audio Device Detection ──────────────────────────────────────────
    _t = time.time()
    _detect_audio_devices()
    main_logger.info("[BOOT] PyAudio in %.2fs", time.time() - _t)

    # ── Boot: Disk space check ────────────────────────────────────────────────
    _check_disk_space()

    # ── Boot: Startup Health Check ────────────────────────────────────────────
    state.set_status("health_check")
    print("Running health checks...")
    try:
        from jarvis.core.health import run_health_checks, print_health_report, get_problems_speech
        results = run_health_checks()
        print_health_report(results)
        problems_speech = get_problems_speech(results)
    except Exception as e:
        main_logger.warning(f"Health check error: {e}")
        results = []
        problems_speech = ""

    # Check microphone failure
    mic_failed = any(
        r.message == "Microphone" and r.status == "fail"
        for r in results
    )
    if mic_failed:
        print("\n[FATAL] Microphone check failed. Cannot proceed without microphone.")
        print("Please check your microphone and try again.\n")
        try:
            from jarvis.core.led import set_mode, LedMode
            set_mode(LedMode.CRITICAL)
        except Exception:
            pass
        sys.exit(1)

    # ── Boot: AI Init ─────────────────────────────────────────────────────────
    _t = time.time()
    state.set_status("ai_init")
    try:
        ai.init(api_key)
        _metrics.record_api_call("ai_init")
    except Exception as e:
        main_logger.error(f"Failed to initialize AI: {e}")
        sys.exit(1)
    main_logger.info("[BOOT] Gemini-check in %.2fs", time.time() - _t)

    # ── Boot: Ollama check (already done in ai.init, just log) ───────────────
    main_logger.info("[BOOT] Ollama-check done")

    # ── Session resume ────────────────────────────────────────────────────────
    if ai.load_session(SESSION_RESUME_WINDOW_S):
        main_logger.info("Previous session resumed.")

    # ── Boot: Load Plugins ────────────────────────────────────────────────────
    _t = time.time()
    state.set_status("loading_plugins")
    enabled = cfg.get("plugins", "enabled") or list(PLUGIN_SPECS.keys())
    for warning in validate_plugin_names(enabled):
        main_logger.warning(warning)
    instances, memory_plugin, _plugin_statuses = load_plugins(enabled, ai.register_plugin, main_logger)
    main_logger.info("[BOOT] Plugins in %.2fs", time.time() - _t)

    # Display banner
    _banner(memory_plugin, instances)

    # ── Boot: Start Background Monitors ───────────────────────────────────────
    _t = time.time()
    threading.Thread(target=_metrics_reporter, daemon=True, name="metrics").start()
    threading.Thread(target=_runtime_monitor, daemon=True, name="runtime-monitor").start()
    threading.Thread(target=_memory_watchdog, daemon=True, name="mem-watchdog").start()
    threading.Thread(target=_software_watchdog, daemon=True, name="sw-watchdog").start()
    threading.Thread(target=_wifi_watchdog, daemon=True, name="wifi-watchdog").start()
    threading.Thread(target=_disk_monitor, daemon=True, name="disk-monitor").start()
    threading.Thread(target=_display_timeout_monitor, daemon=True, name="display-timeout").start()
    threading.Thread(target=_systemd_watchdog, daemon=True, name="systemd-wd").start()
    start_context_monitor()
    start_proactive_monitor()
    if cfg.get("screen_monitor", "enabled", default=False):
        global _screen_monitor
        try:
            from jarvis.core.screen_monitor import ScreenMonitor
            _screen_monitor = ScreenMonitor()
            _screen_monitor.start()
        except Exception as _e:
            main_logger.warning("[BOOT] ScreenMonitor failed to start: %s", _e)
    main_logger.info("[BOOT] Dashboard in %.2fs", time.time() - _t)

    # ── Boot: ntfy inbound command listener ───────────────────────────────────
    threading.Thread(target=_run_ntfy_listener, daemon=True, name="ntfy-cmd-listener").start()

    # ── Boot: Wake Word ───────────────────────────────────────────────────────
    _t = time.time()
    start_background_listener()
    main_logger.info("[BOOT] Wake word in %.2fs", time.time() - _t)

    # ── Boot: Kokoro TTS ──────────────────────────────────────────────────────
    main_logger.info("[BOOT] Kokoro in %.2fs (loaded at import)", 0.0)

    # Calibrate mic
    calibrate_ambient()

    user_name    = cfg.get("user", "name", default="Sir")
    wake_enabled = cfg.get("wake_word", "enabled", default=True)

    # FIX: LED to idle after startup
    try:
        from jarvis.core.led import set_mode, LedMode
        set_mode(LedMode.IDLE)
    except Exception:
        pass

    main_logger.info("[BOOT] Total startup in %.2fs", time.time() - _boot_start)

    # ── Startup Announcement ─────────────────────────────────────────────────
    state.set_status("ready")
    greeting = _time_of_day()
    if problems_speech and problems_speech != "All systems operational.":
        speak(f"JARVIS ready. {problems_speech}")
    else:
        speak("JARVIS ready.")
    voice_session.mark_sleeping()

    # ── Main Loop ───────────────────────────────────────────────────────────────
    main_logger.info("Entering main loop")
    _startup_time = time.time()

    while not _SHUTDOWN_EVENT.is_set():
        _update_heartbeat()
        touch_activity()

        # Daily restart after DAILY_RESTART_UPTIME_S
        if time.time() - _startup_time > DAILY_RESTART_UPTIME_S:
            main_logger.info("Daily restart threshold reached (%.1fh uptime)", DAILY_RESTART_UPTIME_S / 3600)
            speak("Restarting briefly to stay healthy.")
            _shutdown(instances, user_name, exit_code=0)  # raises SystemExit — run_forever() handles restart

        try:
            # FIX: LED to idle when waiting for wake word
            try:
                from jarvis.core.led import set_mode, LedMode
                set_mode(LedMode.IDLE)
            except Exception:
                pass

            if not _activate_voice_session(user_name, wake_enabled):
                break

            touch_activity()

            # FIX: LED to recording when listening
            try:
                from jarvis.core.led import set_mode, LedMode
                set_mode(LedMode.RECORDING)
            except Exception:
                pass

            _run_followup_session(user_name, instances)

        except KeyboardInterrupt:
            _shutdown(instances, user_name)
            break
        except SystemExit:
            break
        except Exception as e:
            main_logger.exception(f"Unhandled error in main loop: {e}")
            _metrics.record_error(str(e))
            voice_session.reset_follow_up()
            try:
                from jarvis.core.led import set_mode, LedMode
                set_mode(LedMode.ERROR)
            except Exception:
                pass
            try:
                speak("I encountered an error. Please try again.")
            except Exception:
                pass

    # Cleanup
    _shutdown(instances, user_name)


def run_forever():
    """FIX: Crash recovery wrapper — auto-restarts main() up to 3 times in 5 minutes."""
    max_crashes = 3
    window_s = 300  # 5 minutes
    crash_times: list[float] = []

    while True:
        try:
            main()
            break  # Clean exit
        except SystemExit:
            break  # Intentional shutdown
        except KeyboardInterrupt:
            break  # User interrupt
        except Exception as e:
            now = time.time()
            crash_times = [t for t in crash_times if now - t < window_s]
            crash_times.append(now)

            if len(crash_times) >= max_crashes:
                main_logger.critical(
                    "Jarvis crashed %d times in %ds — not restarting. Last error: %s",
                    max_crashes, window_s, e,
                )
                break

            main_logger.error(
                "Jarvis crashed (attempt %d/%d in window). Restarting in 5s... Error: %s",
                len(crash_times), max_crashes, e,
            )
            time.sleep(5)


if __name__ == "__main__":
    run_forever()
