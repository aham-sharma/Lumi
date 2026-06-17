"""
jarvis/core/audio.py - Audio device discovery and management.

Scans available audio input/output devices and selects the best match
for the BOYA BY-M1 microphone (via USB sound adapter) and speakers.

Cross-platform: PyAudio on Windows, ALSA checks on Linux/Pi.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from typing import Optional

logger = logging.getLogger("jarvis.audio")

# Keywords that identify USB sound adapters (C-Media chipset common in USB dongles)
_USB_ADAPTER_KEYWORDS = [
    "usb", "c-media", "cmedia", "usb audio", "usb pnp",
    "usb sound", "audio adapter", "generic usb",
]

# Keywords for built-in audio (deprioritize these)
_BUILTIN_KEYWORDS = ["bcm", "hdmi", "built-in", "headphones", "internal"]


def find_input_device_index() -> Optional[int]:
    """
    Scan PyAudio devices to find the best microphone input.
    Prioritizes USB sound adapters (for BOYA BY-M1 mic).
    Returns device index or None for system default.
    """
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
    except (ImportError, Exception) as e:
        logger.warning("PyAudio not available for device scan: %s", e)
        return None

    try:
        usb_candidates: list[tuple[int, str]] = []
        other_candidates: list[tuple[int, str]] = []

        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
            except Exception:
                continue

            name = str(info.get("name", "")).lower()
            max_channels = info.get("maxInputChannels", 0)

            if max_channels < 1:
                continue  # Not an input device

            # Check if it's a USB adapter
            is_usb = any(kw in name for kw in _USB_ADAPTER_KEYWORDS)
            if is_usb:
                usb_candidates.append((i, name))
                logger.debug("USB input device found: [%d] %s", i, name)
            elif not any(kw in name for kw in _BUILTIN_KEYWORDS):
                other_candidates.append((i, name))

        # Prefer USB adapter, fall back to other external, then None (system default)
        if usb_candidates:
            idx, name = usb_candidates[0]
            logger.info("Selected input device: [%d] %s (USB adapter)", idx, name)
            return idx
        elif other_candidates:
            idx, name = other_candidates[0]
            logger.info("Selected input device: [%d] %s", idx, name)
            return idx
        else:
            logger.info("No specific input device found — using system default.")
            return None

    finally:
        pa.terminate()


def find_output_device_name() -> Optional[str]:
    """
    Find the best audio output device name.
    Prioritizes USB/external speakers over HDMI/built-in.
    Returns device name or None for system default.
    """
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
    except (ImportError, Exception) as e:
        logger.warning("PyAudio not available for output scan: %s", e)
        return None

    try:
        usb_outputs: list[str] = []
        other_outputs: list[str] = []

        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
            except Exception:
                continue

            name = str(info.get("name", ""))
            max_channels = info.get("maxOutputChannels", 0)

            if max_channels < 1:
                continue  # Not an output device

            lower_name = name.lower()
            is_usb = any(kw in lower_name for kw in _USB_ADAPTER_KEYWORDS)
            if is_usb:
                usb_outputs.append(name)
            elif not any(kw in lower_name for kw in _BUILTIN_KEYWORDS):
                other_outputs.append(name)

        if usb_outputs:
            logger.info("Selected output device: %s (USB)", usb_outputs[0])
            return usb_outputs[0]
        elif other_outputs:
            logger.info("Selected output device: %s", other_outputs[0])
            return other_outputs[0]
        else:
            logger.info("No specific output device found — using system default.")
            return None

    finally:
        pa.terminate()


def list_audio_devices() -> str:
    """
    Return a human-readable summary of all audio devices.
    Used by health checks and startup banner.
    """
    try:
        import pyaudio
        pa = pyaudio.PyAudio()
    except (ImportError, Exception):
        return "PyAudio not available — cannot list audio devices."

    try:
        lines = []
        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                name = info.get("name", "?")
                inp = info.get("maxInputChannels", 0)
                out = info.get("maxOutputChannels", 0)
                direction = ""
                if inp > 0 and out > 0:
                    direction = "IN/OUT"
                elif inp > 0:
                    direction = "IN"
                elif out > 0:
                    direction = "OUT"
                else:
                    continue  # Skip devices with no channels
                lines.append(f"  [{i}] {name} ({direction})")
            except Exception:
                continue

        if not lines:
            return "No audio devices found."
        return "Audio devices:\n" + "\n".join(lines)

    finally:
        pa.terminate()


def check_alsa_config() -> bool:
    """
    On Linux, check if ALSA is configured for the USB sound adapter.
    Returns True if configuration looks correct.
    """
    if os.name == "nt":
        return True  # Not applicable on Windows

    try:
        result = subprocess.run(
            ["aplay", "-l"],
            capture_output=True, text=True, timeout=5,
        )
        output = result.stdout.lower()
        has_usb = any(kw in output for kw in _USB_ADAPTER_KEYWORDS)
        if has_usb:
            logger.info("ALSA: USB audio device detected.")
        else:
            logger.warning("ALSA: No USB audio device found. Check your sound card.")
        return has_usb
    except FileNotFoundError:
        logger.debug("aplay not found — ALSA check skipped (not Linux?).")
        return True
    except Exception as e:
        logger.warning("ALSA check failed: %s", e)
        return False
