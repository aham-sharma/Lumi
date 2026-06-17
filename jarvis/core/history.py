"""
jarvis/core/history.py - Command history and undo system.

Maintains a command_history deque of the last 20 executed actions.
Plugins register undo functions when they run. undo_last_action()
calls the most recent undo_fn if available.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

logger = logging.getLogger("jarvis.history")

HISTORY_MAX = 20


@dataclass
class HistoryEntry:
    tool_name: str
    args: dict[str, Any]
    result: str
    timestamp: datetime = field(default_factory=datetime.now)
    undo_fn: Callable[[], bool] | None = None


_command_history: deque[HistoryEntry] = deque(maxlen=HISTORY_MAX)
_history_lock = threading.Lock()


def record_action(
    tool_name: str,
    args: dict[str, Any],
    result: str,
    undo_fn: Callable[[], bool] | None = None,
) -> None:
    """
    Record an action to the history.
    undo_fn is optional — if provided it will be called on undo.
    """
    entry = HistoryEntry(
        tool_name=tool_name,
        args=args,
        result=result,
        undo_fn=undo_fn,
    )
    with _history_lock:
        _command_history.append(entry)
    logger.debug("Recorded action: %s(%s)", tool_name, args)


def get_history() -> list[HistoryEntry]:
    """Return a list of all history entries (newest last)."""
    with _history_lock:
        return list(_command_history)


def undo_last_action() -> str:
    """
    Call the undo_fn of the most recent action, if available.
    Returns a description of what happened.

    FIX: Pop the entry atomically under the lock before executing undo_fn.
    If undo fails, re-append. This prevents a concurrent record_action()
    from causing the wrong entry to be popped.
    """
    with _history_lock:
        if not _command_history:
            return "No actions to undo."
        entry = _command_history.pop()

    if entry.undo_fn is None:
        # Put it back — we didn't actually undo anything
        with _history_lock:
            _command_history.append(entry)
        return (
            f"I can't undo that one Sir, but here's what I did: "
            f"{entry.tool_name} with {entry.args}"
        )

    try:
        success = entry.undo_fn()
        if success:
            return f"Undone: {entry.tool_name}."
        else:
            # Undo failed — put entry back
            with _history_lock:
                _command_history.append(entry)
            return f"Undo failed for {entry.tool_name}."
    except Exception as e:
        logger.error("Undo error for %s: %s", entry.tool_name, e)
        # Put entry back on failure
        with _history_lock:
            _command_history.append(entry)
        return f"Undo error: {e}"


def clear_history() -> None:
    """Clear all history (e.g. on user switch)."""
    with _history_lock:
        _command_history.clear()
