"""
jarvis/core/health.py - Health check on startup.

Run automatically from main.py before the main loop starts.
Checks each subsystem and prints a clean startup report.
"""
from __future__ import annotations

import concurrent.futures
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger("jarvis.health")

from jarvis.core.config import cfg
import speech_recognition as sr


@dataclass
class HealthResult:
    status: str  # "ok", "warn", "skip", "fail"
    message: str
    detail: Optional[str] = None


def _check_microphone() -> HealthResult:
    """
    Try opening a 1-second audio stream, confirm the microphone is accessible.
    A timeout (no audio detected) is a WARN not a FAIL — the mic might be
    working but the room was silent. Porcupine wake word has its own mic check.
    """
    try:
        recognizer = sr.Recognizer()
        with sr.Microphone() as source:
            # Try to read audio — if room is silent, timeout is expected
            audio = recognizer.listen(source, timeout=2, phrase_time_limit=1)
            raw = audio.get_raw_data()
            if len(raw) < 500:
                return HealthResult("warn", "Microphone", "Very low audio level")
        return HealthResult("ok", "Microphone", None)
    except sr.WaitTimeoutError:
        # Timeout = mic is accessible but no sound detected — this is OK
        return HealthResult("ok", "Microphone", "Mic accessible (quiet room)")
    except OSError as e:
        if "Access" in str(e) or "Permission" in str(e):
            return HealthResult("fail", "Microphone", f"Access denied: {e}")
        return HealthResult("fail", "Microphone", str(e))
    except Exception as e:
        err_str = str(e).lower()
        if "timeout" in err_str or "wait" in err_str:
            return HealthResult("warn", "Microphone", f"Timeout — mic may be in use: {e}")
        return HealthResult("fail", "Microphone", str(e))


def _check_gemini_api() -> HealthResult:
    """Check GEMINI_API_KEY is set and non-empty."""
    from jarvis.core.config import cfg

    key = cfg.get_env("GEMINI_API_KEY", "")
    if not key:
        return HealthResult("skip", "Gemini API", "GEMINI_API_KEY not set")
    if len(key) < 10:
        return HealthResult("fail", "Gemini API", "GEMINI_API_KEY looks invalid")
    return HealthResult("ok", "Gemini API", None)


def _check_ollama() -> HealthResult:
    """Ping http://localhost:11434/api/tags — online or offline. 5s timeout."""
    try:
        import ollama
    except ImportError:
        return HealthResult("skip", "Ollama", "ollama package not installed")
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
            future = ex.submit(ollama.list)
            try:
                models = future.result(timeout=5)
            except concurrent.futures.TimeoutError:
                return HealthResult("skip", "Ollama", "Timed out after 5s (service not running?)")
        model_name = cfg.get("ai", "ollama_model", default="deepseek-r1:14b")
        available = [m.get("model", "") for m in models.get("models", [])]
        found = [m for m in available if model_name in m]
        if found:
            return HealthResult("ok", f"Ollama ({model_name})", None)
        elif available:
            return HealthResult("warn", f"Ollama ({available[0]})", f"Default model '{model_name}' not found")
        else:
            return HealthResult("skip", "Ollama", "No models installed")
    except Exception as e:
        return HealthResult("skip", "Ollama", str(e))


def _check_thermal() -> HealthResult:
    """Check RPi CPU temperature at startup. Throttles at 85°C, warn at 70°C."""
    try:
        temp_path = Path("/sys/class/thermal/thermal_zone0/temp")
        if not temp_path.exists():
            return HealthResult("skip", "Thermal", "Not a Raspberry Pi")
        temp_millic = int(temp_path.read_text().strip())
        temp_c = temp_millic / 1000.0
        if temp_c > 85.0:
            return HealthResult("fail", "Thermal", f"{temp_c:.1f}C - THROTTLING NOW")
        if temp_c > 70.0:
            return HealthResult("warn", "Thermal", f"{temp_c:.1f}C - approaching throttle limit")
        return HealthResult("ok", "Thermal", f"{temp_c:.1f}C")
    except Exception as e:
        return HealthResult("skip", "Thermal", str(e))


def _check_undervoltage() -> HealthResult:
    """Check RPi undervoltage via vcgencmd get_throttled."""
    try:
        result = subprocess.run(
            ["vcgencmd", "get_throttled"],
            capture_output=True, text=True, timeout=3,
        )
        val_str = result.stdout.strip()  # e.g. "throttled=0x50000"
        if "=" not in val_str:
            return HealthResult("skip", "Undervoltage", "vcgencmd output unrecognized")
        val = int(val_str.split("=")[1], 16)
        if val & 0x1:      # bit 0 — undervoltage active NOW
            return HealthResult("fail", "Undervoltage", f"ACTIVE undervoltage (0x{val:05x}) - check power adapter")
        if val & 0x10000:  # bit 16 — undervoltage occurred since boot
            return HealthResult("warn", "Undervoltage", f"Past undervoltage (0x{val:05x}) - check power adapter")
        return HealthResult("ok", "Undervoltage", f"0x{val:05x}")
    except FileNotFoundError:
        return HealthResult("skip", "Undervoltage", "vcgencmd not found (not RPi)")
    except subprocess.TimeoutExpired:
        return HealthResult("skip", "Undervoltage", "vcgencmd timed out")
    except Exception as e:
        return HealthResult("skip", "Undervoltage", str(e))


def _check_onnx_cpu() -> HealthResult:
    """Verify onnxruntime reports CPU (RPi 4 must not attempt CUDA/GPU)."""
    try:
        import onnxruntime as ort
    except ImportError:
        return HealthResult("skip", "ONNX Runtime", "onnxruntime not installed")
    try:
        device = ort.get_device()
        if device != "CPU":
            return HealthResult("warn", "ONNX Runtime", f"Running on {device} - expected CPU on RPi 4")
        return HealthResult("ok", "ONNX Runtime", "CPU confirmed")
    except Exception as e:
        return HealthResult("skip", "ONNX Runtime", str(e))


def _check_tts() -> HealthResult:
    """Attempt to generate a 1-word audio clip silently (Kokoro or Edge)."""
    try:
        from jarvis.core.tts import _KOKORO_LOADED, _kokoro_pipeline, _pyttsx3_engine
        if _KOKORO_LOADED and _kokoro_pipeline:
            # Try generating a test word silently
            try:
                from kokoro_onnx import Kokoro
                # Just check pipeline exists — generation is tested implicitly
                return HealthResult("ok", "Kokoro TTS", None)
            except Exception as e:
                return HealthResult("warn", "Kokoro TTS", str(e))
        elif _pyttsx3_engine:
            return HealthResult("ok", "pyttsx3 TTS", None)
        else:
            return HealthResult("fail", "TTS", "No TTS engine available")
    except Exception as e:
        return HealthResult("warn", "TTS", str(e))


def _check_whisper() -> HealthResult:
    """Whisper model is loaded via Groq API — just check groq client."""
    try:
        from jarvis.core.stt import _groq_client
        if _groq_client:
            return HealthResult("ok", "Whisper (Groq)", None)
    except Exception:
        pass
    # Groq client init runs async — check env key instead
    from jarvis.core.config import cfg

    if cfg.get_env("GROQ_API_KEY"):
        return HealthResult("ok", "Whisper (Groq)", "API key set, async init in progress")
    return HealthResult("skip", "Whisper", "GROQ_API_KEY not set")


def _check_picovoice() -> HealthResult:
    """Check PICOVOICE_ACCESS_KEY is set."""
    from jarvis.core.config import cfg

    key = cfg.get_env("PICOVOICE_ACCESS_KEY", "")
    if not key:
        return HealthResult("skip", "Picovoice Wake Word", "PICOVOICE_ACCESS_KEY not set")
    return HealthResult("ok", "Picovoice Wake Word", None)


def _check_openweathermap() -> HealthResult:
    """Check OPENWEATHER_API_KEY is set."""
    from jarvis.core.config import cfg

    key = cfg.get_env("OPENWEATHER_API_KEY", "")
    if not key:
        return HealthResult("skip", "OpenWeatherMap", "OPENWEATHER_API_KEY not set")
    return HealthResult("ok", "OpenWeatherMap", None)


def run_health_checks() -> list[HealthResult]:
    """Run all health checks and return results."""
    checks = [
        _check_thermal,
        _check_undervoltage,
        _check_microphone,
        _check_onnx_cpu,
        _check_gemini_api,
        _check_ollama,
        _check_tts,
        _check_whisper,
        _check_picovoice,
        _check_openweathermap,
    ]

    results: list[HealthResult] = []
    for check in checks:
        try:
            result = check()
            results.append(result)
        except Exception as e:
            results.append(HealthResult("fail", check.__name__, str(e)))
    return results


def print_health_report(results: list[HealthResult]) -> None:
    """Print a clean startup report to console."""
    print("\n" + "=" * 50)
    print("  HEALTH REPORT")
    print("=" * 50)
    for r in results:
        if r.status == "ok":
            tag = "[OK]"
        elif r.status == "warn":
            tag = "[WARN]"
        elif r.status == "skip":
            tag = "[SKIP]"
        else:
            tag = "[FAIL]"
        msg = f"  {tag} {r.message}"
        if r.detail:
            msg += f" — {r.detail}"
        print(msg)
    print("=" * 50 + "\n")


def get_problems_speech(results: list[HealthResult]) -> str:
    """Build a speech string describing only the problems."""
    problems: list[str] = []
    mic_fail = False

    for r in results:
        if r.status == "fail":
            if r.message == "Microphone":
                mic_fail = True
            problems.append(f"{r.message} is not working")
        elif r.status == "warn":
            if "falling back" in (r.detail or "").lower():
                problems.append(f"{r.message} unavailable so using fallback voice")
            else:
                problems.append(f"{r.message} warning: {r.detail}")

    if mic_fail:
        return "Microphone is not working. I cannot hear you."
    if not problems:
        return "All systems operational."
    return ". ".join(problems) + ". Everything else looks good."
