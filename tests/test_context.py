"""
Tests for jarvis.core.context helpers.
"""
from __future__ import annotations

import importlib
import types
import sys
from unittest.mock import patch


def test_screen_context_available_returns_true_when_pygetwindow_imports():
    import jarvis.core.context as context

    fake_gw = types.SimpleNamespace(getActiveWindow=lambda: None)

    with patch.dict(sys.modules, {"pygetwindow": fake_gw}):
        reloaded = importlib.reload(context)

    try:
        assert reloaded.screen_context_available() is True
    finally:
        importlib.reload(context)


def test_context_module_disables_screen_context_when_pygetwindow_missing():
    import jarvis.core.context as context

    original_module = sys.modules.pop("pygetwindow", None)
    real_import = __import__

    def fake_import(name, *args, **kwargs):
        if name == "pygetwindow":
            raise ImportError("missing for test")
        return real_import(name, *args, **kwargs)

    try:
        with patch("builtins.__import__", side_effect=fake_import):
            reloaded = importlib.reload(context)

        assert reloaded.screen_context_available() is False
    finally:
        if original_module is not None:
            sys.modules["pygetwindow"] = original_module
        importlib.reload(context)
