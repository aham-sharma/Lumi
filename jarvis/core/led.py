"""
jarvis/core/led.py - WS2812B LED ring control for Raspberry Pi.

Controls a 24-LED NeoPixel ring connected via SPI on GPIO10.
Uses rpi-ws281x library on Pi, graceful no-op on Windows/non-Pi.

Modes:
  IDLE        - Slow breathing blue
  WAKE_WORD   - White flash
  RECORDING   - Green clockwise spin
  PROCESSING  - Yellow clockwise spin
  SPEAKING    - Cyan pulse
  ERROR       - Red flash x3
  STARTUP     - Rainbow sweep
  OFFLINE     - Orange slow breathing
  LOADING     - Purple chase
  HOT         - Red breathing (CPU over-temp)
  CRITICAL    - Rapid red strobe

Requires: pip install rpi-ws281x adafruit-circuitpython-neopixel
"""
from __future__ import annotations

import logging
import math
import threading
import time
from enum import Enum
from typing import Optional

logger = logging.getLogger("jarvis.led")

# ── Hardware constants ───────────────────────────────────────────────────────
LED_COUNT = 24
LED_PIN = 10       # GPIO10 = SPI0 MOSI
LED_BRIGHTNESS = 80  # 0-255 (keep moderate to avoid power issues)
LED_FREQ_HZ = 800000
LED_DMA = 10
LED_INVERT = False
LED_CHANNEL = 0

# ── Try loading the hardware library ─────────────────────────────────────────
_strip = None
_HAS_NEOPIXEL = False

try:
    from rpi_ws281x import PixelStrip, Color
    _HAS_NEOPIXEL = True
except ImportError:
    logger.info("rpi-ws281x not available — LED ring disabled (Windows/non-Pi).")


class LedMode(str, Enum):
    OFF = "off"
    IDLE = "idle"
    WAKE_WORD = "wake_word"
    RECORDING = "recording"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    ERROR = "error"
    STARTUP = "startup"
    OFFLINE = "offline"
    LOADING = "loading"
    HOT = "hot"
    CRITICAL = "critical"


# ── Animation state ──────────────────────────────────────────────────────────
_current_mode: LedMode = LedMode.OFF
_mode_lock = threading.Lock()
_animation_thread: Optional[threading.Thread] = None
_shutdown_event = threading.Event()
_mode_change_event = threading.Event()


# ── Color helpers ────────────────────────────────────────────────────────────

def _color(r: int, g: int, b: int) -> int:
    """Create a 24-bit color value. Compatible with both real and stub Color."""
    if _HAS_NEOPIXEL:
        return Color(r, g, b)
    return (r << 16) | (g << 8) | b


def _set_all(color: int):
    """Set all LEDs to one color."""
    if not _strip:
        return
    for i in range(LED_COUNT):
        _strip.setPixelColor(i, color)
    _strip.show()


def _clear():
    """Turn off all LEDs."""
    _set_all(0)


def _breathing(r: int, g: int, b: int, speed: float = 2.0):
    """Smooth breathing animation. Blocks until mode changes."""
    step = 0
    while not _shutdown_event.is_set() and not _mode_change_event.is_set():
        brightness = (math.sin(step * speed * 0.05) + 1) / 2
        cr = int(r * brightness)
        cg = int(g * brightness)
        cb = int(b * brightness)
        _set_all(_color(cr, cg, cb))
        step += 1
        time.sleep(0.03)


def _spin(r: int, g: int, b: int, speed: float = 0.05, trail: int = 6):
    """Clockwise spinning animation with trail."""
    pos = 0
    while not _shutdown_event.is_set() and not _mode_change_event.is_set():
        if not _strip:
            time.sleep(0.1)
            continue
        for i in range(LED_COUNT):
            dist = (i - pos) % LED_COUNT
            if dist < trail:
                fade = 1.0 - (dist / trail)
                _strip.setPixelColor(i, _color(int(r * fade), int(g * fade), int(b * fade)))
            else:
                _strip.setPixelColor(i, 0)
        _strip.show()
        pos = (pos + 1) % LED_COUNT
        time.sleep(speed)


def _pulse(r: int, g: int, b: int, speed: float = 0.02):
    """Quick pulse animation for speaking."""
    step = 0
    while not _shutdown_event.is_set() and not _mode_change_event.is_set():
        brightness = (math.sin(step * 0.15) + 1) / 2
        cr = int(r * brightness)
        cg = int(g * brightness)
        cb = int(b * brightness)
        _set_all(_color(cr, cg, cb))
        step += 1
        time.sleep(speed)


def _flash(r: int, g: int, b: int, count: int = 3, on_time: float = 0.15, off_time: float = 0.15):
    """Flash all LEDs a fixed number of times, then return to off."""
    for _ in range(count):
        if _shutdown_event.is_set() or _mode_change_event.is_set():
            break
        _set_all(_color(r, g, b))
        time.sleep(on_time)
        _clear()
        time.sleep(off_time)


def _rainbow_sweep(cycles: int = 2, speed: float = 0.01):
    """Rainbow sweep for startup."""
    if not _strip:
        return
    for _ in range(cycles):
        for offset in range(256):
            if _shutdown_event.is_set() or _mode_change_event.is_set():
                return
            for i in range(LED_COUNT):
                pos = ((i * 256 // LED_COUNT) + offset) & 255
                if pos < 85:
                    _strip.setPixelColor(i, _color(pos * 3, 255 - pos * 3, 0))
                elif pos < 170:
                    pos -= 85
                    _strip.setPixelColor(i, _color(255 - pos * 3, 0, pos * 3))
                else:
                    pos -= 170
                    _strip.setPixelColor(i, _color(0, pos * 3, 255 - pos * 3))
            _strip.show()
            time.sleep(speed)


def _strobe(r: int, g: int, b: int, speed: float = 0.05):
    """Rapid strobe for critical errors."""
    while not _shutdown_event.is_set() and not _mode_change_event.is_set():
        _set_all(_color(r, g, b))
        time.sleep(speed)
        _clear()
        time.sleep(speed)


# ── Animation dispatcher ────────────────────────────────────────────────────

def _animation_loop():
    """Main animation thread. Runs until shutdown."""
    global _current_mode

    while not _shutdown_event.is_set():
        _mode_change_event.clear()

        with _mode_lock:
            mode = _current_mode

        try:
            if mode == LedMode.OFF:
                _clear()
                _mode_change_event.wait(timeout=1.0)
            elif mode == LedMode.IDLE:
                _breathing(0, 40, 180)       # Blue breathing
            elif mode == LedMode.WAKE_WORD:
                _flash(255, 255, 255, count=1, on_time=0.2, off_time=0.1)  # White flash
                # Auto-transition — don't stay in wake_word
                with _mode_lock:
                    if _current_mode == LedMode.WAKE_WORD:
                        _current_mode = LedMode.RECORDING
            elif mode == LedMode.RECORDING:
                _spin(0, 200, 50)            # Green spin
            elif mode == LedMode.PROCESSING:
                _spin(220, 180, 0, speed=0.04)  # Yellow spin (faster)
            elif mode == LedMode.SPEAKING:
                _pulse(0, 180, 200)          # Cyan pulse
            elif mode == LedMode.ERROR:
                _flash(255, 0, 0, count=3)   # Red flash x3
                with _mode_lock:
                    if _current_mode == LedMode.ERROR:
                        _current_mode = LedMode.IDLE
            elif mode == LedMode.STARTUP:
                _rainbow_sweep(cycles=1)
                with _mode_lock:
                    if _current_mode == LedMode.STARTUP:
                        _current_mode = LedMode.IDLE
            elif mode == LedMode.OFFLINE:
                _breathing(200, 100, 0)      # Orange breathing
            elif mode == LedMode.LOADING:
                _spin(128, 0, 200, speed=0.03)  # Purple chase
            elif mode == LedMode.HOT:
                _breathing(255, 30, 0, speed=3.0)  # Red breathing (fast)
            elif mode == LedMode.CRITICAL:
                _strobe(255, 0, 0)           # Rapid red strobe
            else:
                _mode_change_event.wait(timeout=1.0)
        except Exception as e:
            logger.debug("LED animation error: %s", e)
            time.sleep(0.5)

    _clear()


# ── Public API ───────────────────────────────────────────────────────────────

def start():
    """Initialize the LED strip and start the animation thread."""
    global _strip, _animation_thread

    if not _HAS_NEOPIXEL:
        logger.info("LED ring not available — running in no-op mode.")
        return

    try:
        _strip = PixelStrip(LED_COUNT, LED_PIN, LED_FREQ_HZ, LED_DMA, LED_INVERT, LED_BRIGHTNESS, LED_CHANNEL)
        _strip.begin()
        _clear()
        logger.info("LED ring initialized (%d LEDs on GPIO%d).", LED_COUNT, LED_PIN)
    except Exception as e:
        logger.warning("Could not initialize LED strip: %s — running in no-op mode.", e)
        _strip = None
        return

    _shutdown_event.clear()
    _animation_thread = threading.Thread(target=_animation_loop, daemon=True, name="led-ring")
    _animation_thread.start()


def set_mode(mode: LedMode):
    """Change the current LED mode. Thread-safe, non-blocking."""
    global _current_mode

    with _mode_lock:
        if _current_mode == mode:
            return
        _current_mode = mode

    _mode_change_event.set()
    logger.debug("LED mode → %s", mode.value)


def get_mode() -> LedMode:
    """Get the current LED mode."""
    with _mode_lock:
        return _current_mode


def shutdown():
    """Stop the animation thread and turn off LEDs."""
    _shutdown_event.set()
    _mode_change_event.set()

    if _animation_thread and _animation_thread.is_alive():
        _animation_thread.join(timeout=3.0)

    _clear()
    logger.info("LED ring shut down.")
