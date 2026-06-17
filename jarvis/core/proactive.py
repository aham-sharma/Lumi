"""
jarvis/core/proactive.py - Proactive notifications.

Background thread runs every 60 seconds, checks conditions, and speaks
alerts if something needs attention. Each notification fires only once
per occurrence (tracked in a set) so it doesn't repeat.

Checks:
  a. CPU above 85% for more than 2 minutes → warn
  b. Battery below 20% and not charging → warn
  c. Calendar events in the next 15 minutes (if calendar plugin available) → announce
  d. Daily morning greeting between 8:00am and 8:15am → greet

Uses psutil (already a dependency).
Daemon thread — does not block shutdown.
"""
from __future__ import annotations

import logging
import threading
import time

from .state import state

logger = logging.getLogger("jarvis.proactive")

_shutdown_event = threading.Event()
_announced: set[str] = set()   # tracks what we've already spoken about

# ── Helpers ──────────────────────────────────────────────────────────────────────

def _speak_async(text: str):
    """Fire a proactive notification via the TTS in a fire-and-forget thread."""
    # FIX (Bug 16): Don't interrupt active conversations or TTS
    try:
        from jarvis.core.tts import is_speaking
        if is_speaking.is_set():
            logger.debug("Proactive notification skipped — TTS is busy.")
            return
    except Exception:
        pass
    try:
        from jarvis.core.session import voice_session
        snap = voice_session.snapshot()
        if snap.phase.name in ("LISTENING", "PROCESSING"):
            logger.debug("Proactive notification skipped — voice session active.")
            return
    except Exception:
        pass

    def _():
        try:
            from jarvis.core.tts import speak
            speak(text)
        except Exception:
            pass
    threading.Thread(target=_, daemon=True, name="proactive-speak").start()


def _format_cpu_message(pct: float) -> str:
    return (
        f"Sir, your CPU has been running hot at {pct:.0f} percent "
        f"for a while now. Want me to check what's running?"
    )


def _format_battery_message(pct: float) -> str:
    return f"Battery at {pct:.0f} percent, Sir. You might want to plug in."


# ── Calendar check ─────────────────────────────────────────────────────────────

def _check_calendar():
    """
    If the calendar plugin is loaded, check for events starting in the next 15 min.
    Uses the plugin's getUpcomingEvents tool if available.
    """
    try:
        from jarvis.core import ai as _ai
        plugins = list(_ai._plugins.values())
        for plugin in plugins:
            if hasattr(plugin, "name") and plugin.name == "calendar":
                # Try to call getUpcomingEvents if the method exists
                if hasattr(plugin, "getUpcomingEvents"):
                    try:
                        events = plugin.getUpcomingEvents(minutes=15)
                        if events:
                            _speak_async(
                                f"Upcoming in your calendar: {events[0].get('summary', 'an event')} "
                                f"in {events[0].get('minutes_until', 'a few')} minutes."
                            )
                            _announced.add("calendar_event")
                    except Exception:
                        pass
                break
    except Exception:
        pass  # Calendar plugin not available — skip silently


# ── Morning greeting ──────────────────────────────────────────────────────────

def _check_morning_greeting():
    """Once per day between 8:00 and 8:15am, greet the user."""
    import datetime
    now = datetime.datetime.now()
    if now.hour == 8 and now.minute < 15:
        if "morning_greeting" not in _announced:
            _speak_async("Good morning Sir. Ready when you are.")
            _announced.add("morning_greeting")


# ── CPU tracker ────────────────────────────────────────────────────────────────

_cpu_high_start: float | None = None   # when CPU first went above threshold


def _check_cpu():
    """CPU above 85% for more than 2 minutes → warn."""
    global _cpu_high_start
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=0.5)
        if cpu > 85:
            if _cpu_high_start is None:
                _cpu_high_start = time.time()
            elif time.time() - _cpu_high_start > 120 and "cpu_high" not in _announced:
                _speak_async(_format_cpu_message(cpu))
                _announced.add("cpu_high")
                _cpu_high_start = None   # reset so we don't re-announce
        else:
            _cpu_high_start = None   # back to normal
            # FIX: Clear cpu_high so it can re-announce on next sustained spike
            _announced.discard("cpu_high")
    except Exception:
        pass


# ── Battery tracker ────────────────────────────────────────────────────────────

_battery_warned = False


def _check_battery():
    """Battery below 20% and not charging → warn."""
    global _battery_warned
    try:
        import psutil
        bat = psutil.sensors_battery()
        if bat and not bat.power_plugged and bat.percent < 20 and not _battery_warned:
            _speak_async(_format_battery_message(bat.percent))
            _announced.add("battery_low")
            _battery_warned = True
        elif bat and bat.power_plugged:
            _battery_warned = False   # reset when plugged in
    except Exception:
        pass


# ── Main poller ────────────────────────────────────────────────────────────────

def _poll():
    while not _shutdown_event.is_set():
        try:
            _check_cpu()
            _check_battery()
            _check_calendar()
            _check_morning_greeting()
        except Exception as e:
            logger.debug("Proactive poll error: %s", e)

        _shutdown_event.wait(timeout=60.0)

        # FIX (Bug 17): Cap _announced set to prevent unbounded growth
        if len(_announced) > 100:
            logger.debug("Clearing _announced set (size: %d)", len(_announced))
            # Keep only the critical tracking entries
            keep = {k for k in _announced if k in ("cpu_high", "battery_low")}
            _announced.clear()
            _announced.update(keep)


def start_proactive_monitor():
    """
    Call from main.py at startup. Starts the background proactive thread.
    Daemon — won't block shutdown.
    """
    t = threading.Thread(target=_poll, daemon=True, name="proactive-monitor")
    t.start()
    logger.info("Proactive monitor started (60s interval).")


def stop_proactive_monitor():
    """Call at shutdown."""
    _shutdown_event.set()
