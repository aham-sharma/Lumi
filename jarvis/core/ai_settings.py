"""
jarvis/core/ai_settings.py - Typed AI settings access.
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import cfg


@dataclass(frozen=True)
class AISettings:
    model: str
    ollama_model: str
    max_tokens: int
    max_history: int
    temperature: float


def get_ai_settings() -> AISettings:
    """Return typed AI settings from config."""
    return AISettings(
        model=cfg.get("ai", "model", default="gemini-2.5-flash"),
        ollama_model=cfg.get("ai", "ollama_model", default="deepseek-r1:7b"),
        max_tokens=int(cfg.get("ai", "max_tokens", default=200)),
        max_history=int(cfg.get("ai", "max_history", default=30)),
        temperature=float(cfg.get("ai", "temperature", default=0.7)),
    )
