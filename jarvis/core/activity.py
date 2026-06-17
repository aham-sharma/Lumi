"""
jarvis/core/activity.py - Lightweight action/activity log for dashboard visibility.
"""
from __future__ import annotations

import json
import tempfile
import threading
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_ACTIVITY = 100
_DEFAULT_ACTIVITY_PATH = Path.home() / ".jarvis" / "activity.json"
_ACTIVITY_PATH = _DEFAULT_ACTIVITY_PATH


@dataclass
class ActivityEntry:
    kind: str
    status: str
    title: str
    detail: str
    created_at: datetime = field(default_factory=datetime.utcnow)
    meta: dict[str, Any] = field(default_factory=dict)


_entries: deque[ActivityEntry] = deque(maxlen=MAX_ACTIVITY)
_lock = threading.Lock()


def _save() -> None:
    global _ACTIVITY_PATH
    payload = []
    for item in _entries:
        row = asdict(item)
        row["created_at"] = item.created_at.isoformat() + "Z"
        payload.append(row)
    try:
        _ACTIVITY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _ACTIVITY_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        _ACTIVITY_PATH = Path(tempfile.gettempdir()) / "jarvis_activity.json"
        _ACTIVITY_PATH.parent.mkdir(parents=True, exist_ok=True)
        _ACTIVITY_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _load() -> None:
    if not _ACTIVITY_PATH.exists():
        return
    try:
        data = json.loads(_ACTIVITY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return
    for row in data[-MAX_ACTIVITY:]:
        created = str(row.get("created_at", "")).replace("Z", "")
        try:
            created_at = datetime.fromisoformat(created)
        except Exception:
            created_at = datetime.utcnow()
        _entries.append(
            ActivityEntry(
                kind=row.get("kind", "action"),
                status=row.get("status", "completed"),
                title=row.get("title", ""),
                detail=row.get("detail", ""),
                created_at=created_at,
                meta=row.get("meta", {}) or {},
            )
        )


def log_activity(kind: str, status: str, title: str, detail: str, meta: dict[str, Any] | None = None) -> None:
    entry = ActivityEntry(kind=kind, status=status, title=title, detail=detail, meta=meta or {})
    with _lock:
        _entries.append(entry)
        _save()


def get_activity(limit: int = 30) -> list[dict[str, Any]]:
    with _lock:
        items = list(_entries)[-limit:]
    result = []
    for item in reversed(items):
        payload = asdict(item)
        payload["created_at"] = item.created_at.isoformat() + "Z"
        result.append(payload)
    return result


_load()
