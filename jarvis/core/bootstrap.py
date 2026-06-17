"""
jarvis/core/bootstrap.py - Startup helpers for plugin discovery and loading.
"""
from __future__ import annotations

import importlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable

logger = logging.getLogger("jarvis.bootstrap")

PLUGIN_SPECS: dict[str, tuple[str, str]] = {
    "weather": ("jarvis.plugins.weather", "WeatherPlugin"),
    "music": ("jarvis.plugins.music", "MusicPlugin"),
    "browser": ("jarvis.plugins.browser", "BrowserPlugin"),
    "apps": ("jarvis.plugins.apps", "AppsPlugin"),
    "system_control": ("jarvis.plugins.system_control", "SystemControlPlugin"),
    "email": ("jarvis.plugins.email", "EmailPlugin"),
    "files": ("jarvis.plugins.files", "FilesPlugin"),
    "timer": ("jarvis.plugins.timer", "TimerPlugin"),
    "memory": ("jarvis.plugins.memory", "MemoryPlugin"),
    "screen_vision": ("jarvis.plugins.screen_vision", "ScreenVisionPlugin"),
    "messaging": ("jarvis.plugins.messaging", "MessagingPlugin"),
    "datetime": ("jarvis.plugins.datetime_plugin", "DateTimePlugin"),
    "news": ("jarvis.plugins.news", "NewsPlugin"),
    "routines": ("jarvis.plugins.routines", "RoutinesPlugin"),
    "calendar": ("jarvis.plugins.calendar_plugin", "CalendarPlugin"),
    "smarthome": ("jarvis.plugins.smarthome", "SmartHomePlugin"),
    "dashboard": ("jarvis.plugins.dashboard", "DashboardPlugin"),
    "home_assistant": ("jarvis.plugins.home_assistant", "HomeAssistantPlugin"),
    "reminders": ("jarvis.plugins.reminders", "RemindersPlugin"),
    "autoreply": ("jarvis.plugins.autoreply", "AutoreplyPlugin"),
    "tickets": ("jarvis.plugins.tickets", "TicketsPlugin"),
    "github": ("jarvis.plugins.github", "GitHubPlugin"),
    "stocks": ("jarvis.plugins.stocks", "StocksPlugin"),
    "notes": ("jarvis.plugins.notes", "NotesPlugin"),
    "health": ("jarvis.plugins.health", "HealthPlugin"),
    "webhook": ("jarvis.plugins.webhook", "WebhookPlugin"),
    "expense": ("jarvis.plugins.expense", "ExpensePlugin"),
    "slack": ("jarvis.plugins.slack", "SlackPlugin"),
    "discord": ("jarvis.plugins.discord", "DiscordPlugin"),
    "cicd": ("jarvis.plugins.cicd", "CICDPlugin"),
    "run_code": ("jarvis.plugins.run_code", "RunCodePlugin"),
    "self_learn": ("jarvis.plugins.self_learn", "SelfLearnPlugin"),
    "search": ("jarvis.plugins.search", "SearchPlugin"),
    "volume": ("jarvis.plugins.volume", "VolumePlugin"),
    "computer_use": ("jarvis.plugins.computer_use", "ComputerUsePlugin"),
    "shell": ("jarvis.plugins.shell", "ShellPlugin"),
    "utilities": ("jarvis.plugins.utilities", "UtilitiesPlugin"),
    "spreadsheet": ("jarvis.plugins.spreadsheet", "SpreadsheetPlugin"),
    "documents": ("jarvis.plugins.documents", "DocumentsPlugin"),
    "image_tools": ("jarvis.plugins.image_tools", "ImageToolsPlugin"),
    "api_request": ("jarvis.plugins.api_request", "ApiRequestPlugin"),
    "data_tools": ("jarvis.plugins.data_tools", "DataToolsPlugin"),
    "charts": ("jarvis.plugins.charts", "ChartsPlugin"),
    "capture": ("jarvis.plugins.capture", "CapturePlugin"),
    "system_power": ("jarvis.plugins.system_power", "SystemPowerPlugin"),
    "developer_tools": ("jarvis.plugins.developer_tools", "DeveloperToolsPlugin"),
    "security_tools": ("jarvis.plugins.security_tools", "SecurityToolsPlugin"),
    "productivity": ("jarvis.plugins.productivity", "ProductivityPlugin"),
    "web_scraper": ("jarvis.plugins.web_scraper", "WebScraperPlugin"),
    "monitor": ("jarvis.plugins.monitor", "MonitorPlugin"),
    "notify": ("jarvis.plugins.notify", "NotifyPlugin"),
    "ocr_tools": ("jarvis.plugins.ocr_tools", "OcrToolsPlugin"),
    "window_manager": ("jarvis.plugins.window_manager", "WindowManagerPlugin"),
    "browser_auto": ("jarvis.plugins.browser_auto", "BrowserAutoPlugin"),
    "pdf_reader": ("jarvis.plugins.pdf_reader", "PdfReaderPlugin"),
    "translation": ("jarvis.plugins.translation", "TranslationPlugin"),
    "screen_recorder": ("jarvis.plugins.screen_recorder", "ScreenRecorderPlugin"),
    "network_tools": ("jarvis.plugins.network_tools", "NetworkToolsPlugin"),
    "audio_recorder": ("jarvis.plugins.audio_recorder", "AudioRecorderPlugin"),
}


@dataclass
class PluginLoadStatus:
    name: str
    ok: bool
    detail: str = ""


def get_plugin_class(name: str) -> type:
    """Resolve a plugin class lazily from the registry."""
    module_name, class_name = PLUGIN_SPECS[name]
    module = importlib.import_module(module_name)
    return getattr(module, class_name)


def validate_plugin_names(enabled: list[str]) -> list[str]:
    """Return config warnings for unknown plugin names."""
    warnings: list[str] = []
    for name in enabled:
        if name not in PLUGIN_SPECS:
            warnings.append(f"Unknown plugin '{name}' is enabled in config and will be skipped.")
    return warnings


def load_plugins(
    enabled: list[str],
    register_plugin: Callable[[Any], None],
    log: logging.Logger | None = None,
) -> tuple[list[Any], Any | None, list[PluginLoadStatus]]:
    """Load enabled plugins in parallel (ThreadPoolExecutor) and keep startup resilient to failures."""
    active_logger = log or logger
    instances: list[Any] = []
    statuses: list[PluginLoadStatus] = []
    memory_plugin: Any | None = None

    def load_one(name: str) -> tuple[str, Any | None, PluginLoadStatus]:
        try:
            cls = get_plugin_class(name)
            inst = cls()
            inst.startup()
            return name, inst, PluginLoadStatus(name=name, ok=True)
        except Exception as e:
            active_logger.exception("Failed to load plugin '%s': %s", name, e)
            return name, None, PluginLoadStatus(name=name, ok=False, detail=str(e))

    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {executor.submit(load_one, name): name for name in enabled if name in PLUGIN_SPECS}
        for future in as_completed(futures):
            name, inst, status = future.result()
            if status.ok and inst is not None:
                register_plugin(inst)
                instances.append(inst)
                if getattr(inst, "name", name) == "memory":
                    memory_plugin = inst
            statuses.append(status)

    return instances, memory_plugin, statuses
