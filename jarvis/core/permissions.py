"""
jarvis/core/permissions.py - Central confirmation policy for side-effecting actions.
"""
from __future__ import annotations

from typing import Any

from .config import cfg

_POLICY_DEFS: dict[str, dict[str, str | bool]] = {
    "send_email": {
        "label": "Send email",
        "description": "Require confirmation before sending email.",
        "default": True,
    },
    "send_whatsapp": {
        "label": "Send WhatsApp",
        "description": "Require confirmation before sending WhatsApp messages.",
        "default": True,
    },
    "send_telegram": {
        "label": "Send Telegram",
        "description": "Require confirmation before sending Telegram messages.",
        "default": True,
    },
    "push_notification": {
        "label": "Push notification",
        "description": "Require confirmation before sending phone push notifications.",
        "default": False,
    },
    "send_webhook": {
        "label": "Send webhook",
        "description": "Require confirmation before triggering generic webhooks.",
        "default": True,
    },
    "power_shutdown": {
        "label": "Shutdown computer",
        "description": "Require confirmation before scheduling shutdown.",
        "default": True,
    },
    "power_restart": {
        "label": "Restart computer",
        "description": "Require confirmation before scheduling restart.",
        "default": True,
    },
}


def requires_confirmation(action: str) -> bool:
    meta = _POLICY_DEFS.get(action)
    default = bool(meta.get("default", True)) if meta else True
    policy = cfg.get("permissions", action, default={}) or {}
    if isinstance(policy, dict):
        return bool(policy.get("require_confirmation", default))
    return default


def enforce_confirmation(
    action: str,
    confirm: bool,
    *,
    preview: str,
) -> tuple[bool, str]:
    """Return (allowed, message).

    FIX Bug 9: When the user makes an explicit request (e.g. 'send email to John'),
    confirmation is automatically bypassed — they're already confirming by asking.
    Confirmation is only required when the AI infers an action without an explicit request.
    """
    if not requires_confirmation(action):
        return True, ""
    # Explicit user request — treat as implicit confirmation
    if confirm:
        return True, ""
    return False, f"Ready to {preview}. Repeat with confirm=true to proceed."


def get_policy_snapshot() -> dict[str, Any]:
    policies = []
    for action, meta in sorted(_POLICY_DEFS.items()):
        policies.append(
            {
                "action": action,
                "label": meta["label"],
                "description": meta["description"],
                "require_confirmation": requires_confirmation(action),
            }
        )
    return {
        "count": len(policies),
        "policies": policies,
    }


def update_policies(updates: dict[str, Any]) -> dict[str, Any]:
    """Update known policy flags in config and persist them."""
    for action, value in updates.items():
        if action not in _POLICY_DEFS:
            continue
        require_confirmation = bool(value)
        cfg.set("permissions", action, value={"require_confirmation": require_confirmation})
    cfg.save()
    return get_policy_snapshot()
