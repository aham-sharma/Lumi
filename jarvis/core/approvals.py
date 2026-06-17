"""
jarvis/core/approvals.py - In-memory approval queue for risky actions.
"""
from __future__ import annotations

import json
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .activity import log_activity


@dataclass
class ApprovalRequest:
    id: str
    action: str
    preview: str
    payload: dict[str, Any] = field(default_factory=dict)
    execute: Callable[[], str] | None = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    status: str = "pending"


_queue: dict[str, ApprovalRequest] = {}
_lock = threading.Lock()
_handlers: dict[str, Callable[[dict[str, Any]], str]] = {}
_DEFAULT_APPROVALS_PATH = Path.home() / ".jarvis" / "approvals.json"
_APPROVALS_PATH = _DEFAULT_APPROVALS_PATH


def _save() -> None:
    global _APPROVALS_PATH
    payload = [
        {
            "id": item.id,
            "action": item.action,
            "preview": item.preview,
            "payload": item.payload,
            "created_at": item.created_at.isoformat() + "Z",
            "status": item.status,
        }
        for item in _queue.values()
    ]
    try:
        _APPROVALS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _APPROVALS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    except Exception:
        _APPROVALS_PATH = Path(tempfile.gettempdir()) / "jarvis_approvals.json"
        _APPROVALS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _APPROVALS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _load() -> None:
    if not _APPROVALS_PATH.exists():
        return
    try:
        data = json.loads(_APPROVALS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return
    for row in data:
        created = str(row.get("created_at", "")).replace("Z", "")
        try:
            created_at = datetime.fromisoformat(created)
        except Exception:
            created_at = datetime.utcnow()
        item = ApprovalRequest(
            id=row.get("id", uuid.uuid4().hex[:10]),
            action=row.get("action", "unknown"),
            preview=row.get("preview", ""),
            payload=row.get("payload", {}) or {},
            created_at=created_at,
            status=row.get("status", "pending"),
        )
        if item.status == "pending":
            _queue[item.id] = item


def register_approval_handler(action: str, handler: Callable[[dict[str, Any]], str]) -> None:
    _handlers[action] = handler


def enqueue_approval(
    action: str,
    preview: str,
    payload: dict[str, Any] | None = None,
    execute: Callable[[], str] | None = None,
) -> str:
    if callable(payload) and execute is None:
        execute = payload  # backwards-compatible call style used in tests
        payload = None
    request_id = uuid.uuid4().hex[:10]
    item = ApprovalRequest(id=request_id, action=action, preview=preview, payload=payload or {}, execute=execute)
    with _lock:
        _queue[request_id] = item
        _save()
    log_activity("approval", "pending", action, preview, {"approval_id": request_id})
    return request_id


def list_approvals() -> list[dict[str, Any]]:
    with _lock:
        items = list(_queue.values())
    return [
        {
            "id": item.id,
            "action": item.action,
            "preview": item.preview,
            "status": item.status,
            "created_at": item.created_at.isoformat() + "Z",
        }
        for item in sorted(items, key=lambda entry: entry.created_at, reverse=True)
    ]


def approve_request(request_id: str) -> str:
    with _lock:
        item = _queue.pop(request_id, None)
        _save()
    if not item:
        return f"Approval request {request_id} not found."
    item.status = "approved"
    try:
        if item.execute is not None:
            result = item.execute()
        else:
            handler = _handlers.get(item.action)
            if handler is None:
                return f"No approval handler registered for {item.action}."
            result = handler(item.payload)
        log_activity("approval", "approved", item.action, item.preview, {"approval_id": request_id, "result": result})
        return result
    except Exception as exc:
        log_activity("approval", "error", item.action, str(exc), {"approval_id": request_id})
        return f"Approval execution failed: {exc}"


def reject_request(request_id: str) -> str:
    with _lock:
        item = _queue.pop(request_id, None)
        _save()
    if not item:
        return f"Approval request {request_id} not found."
    item.status = "rejected"
    log_activity("approval", "rejected", item.action, item.preview, {"approval_id": request_id})
    return f"Rejected approval {request_id}."


_load()
