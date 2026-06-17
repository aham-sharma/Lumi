"""
jarvis/core/plugin.py - Base class every plugin must inherit from.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Any


class Plugin(ABC):
    name: str = ""

    @abstractmethod
    def tools(self) -> list[dict]: ...

    @abstractmethod
    def run(self, tool_name: str, args: dict[str, Any]) -> str: ...

    def startup(self): pass
    def shutdown(self): pass

