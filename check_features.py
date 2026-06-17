"""
check_features.py - Jarvis plugin feature checker.

Tests every plugin's run() method directly — no voice, no STT/TTS, no mic needed.
Usage: python check_features.py
Exit code: 0 = all pass, 1 = at least one FAIL.
"""
from __future__ import annotations

import importlib
import os
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# ── Colour helpers ────────────────────────────────────────────────────────────
_COLOURS = sys.stdout.isatty() and sys.platform != "win32" or (
    sys.platform == "win32" and os.environ.get("TERM") is not None
)

try:
    import colorama
    colorama.init()
    _COLOURS = True
except ImportError:
    pass

_C = {
    "PASS":   "\033[92m",  # green
    "FAIL":   "\033[91m",  # red
    "NO_KEY": "\033[93m",  # yellow
    "SKIP":   "\033[90m",  # dark grey
    "SCHEMA": "\033[94m",  # blue
    "RESET":  "\033[0m",
}

def _col(status: str, text: str) -> str:
    if not _COLOURS:
        return text
    return f"{_C.get(status, '')}{text}{_C['RESET']}"


# ── Result dataclass ──────────────────────────────────────────────────────────
@dataclass
class Result:
    plugin: str
    tool: str
    status: str          # PASS | FAIL | NO_KEY | SKIP | SCHEMA
    detail: str = ""


# ── Test-case definition ──────────────────────────────────────────────────────
@dataclass
class Case:
    plugin: str
    tool: str
    args: dict
    mode: str            # auto | key_gated:<ENV> | schema | skip
    startup: bool = True # call startup() before run()


# ── Cases ─────────────────────────────────────────────────────────────────────
_TMP = os.path.join(tempfile.gettempdir(), "jtest_check.txt")

CASES: list[Case] = [
    # ── datetime ─────────────────────────────────────────────────────────
    Case("datetime", "get_time",    {},                              "auto"),
    Case("datetime", "get_date",    {},                              "auto"),
    Case("datetime", "convert_time",
         {"time": "12:00", "from_timezone": "America/New_York", "to_timezone": "Asia/Kolkata"},
         "auto"),

    # ── timer ─────────────────────────────────────────────────────────────
    Case("timer", "set_timer",    {"duration": "9999 seconds", "label": "jtest_check"}, "auto"),
    Case("timer", "list_timers",  {},                              "auto"),
    Case("timer", "cancel_timer", {"label": "jtest_check"},       "auto"),

    # ── memory ────────────────────────────────────────────────────────────
    Case("memory", "remember_fact", {"key": "jtest_key", "value": "jtest_val"}, "auto"),
    Case("memory", "recall_facts",  {"query": "jtest"},             "auto"),
    Case("memory", "forget_fact",   {"key": "jtest_key"},           "auto"),

    # ── files ─────────────────────────────────────────────────────────────
    Case("files", "create_file", {"filename": "jtest_check.txt", "content": "jarvis feature check", "open_after": False, "directory": tempfile.gettempdir()}, "auto"),
    Case("files", "read_file",   {"path": _TMP},                 "auto"),
    Case("files", "find_files",  {"query": "jtest_check", "directory": tempfile.gettempdir()}, "auto"),
    Case("files", "delete_file", {"path": _TMP},                 "auto"),

    # ── utilities ─────────────────────────────────────────────────────────
    Case("utilities", "calculate",      {"expression": "2**10"},        "auto"),
    Case("utilities", "generate_password", {"length": 12},              "auto"),
    Case("utilities", "encode_decode",  {"text": "hello", "operation": "base64"}, "auto"),

    # ── developer_tools ───────────────────────────────────────────────────
    Case("developer_tools", "git_run",  {"command": "log --oneline -3"}, "auto"),

    # ── monitor (file snapshots) ───────────────────────────────────────────
    Case("monitor", "take_snapshot",   {"target": "https://example.com", "label": "jtest"}, "auto"),
    Case("monitor", "list_snapshots",  {},                              "auto"),
    Case("monitor", "remove_snapshot", {"target": "https://example.com"},    "auto"),

    # ── system_control ────────────────────────────────────────────────────
    Case("system_control", "get_system_info", {}, "auto"),
    Case("system_control", "list_processes",  {}, "auto"),

    # ── productivity ──────────────────────────────────────────────────────
    Case("productivity", "log_habit",   {"habit": "jtest_habit", "note": "feature check"}, "auto"),
    Case("productivity", "get_habits",  {"habit": "jtest_habit"},         "auto"),
    Case("productivity", "journal_entry", {"text": "Feature check entry"}, "auto"),

    # ── notify ────────────────────────────────────────────────────────────
    Case("notify", "send_notification", {"title": "Jarvis Feature Check", "message": "Running"}, "auto"),

    # ── search (no API key) ───────────────────────────────────────────────
    Case("search", "web_search", {"query": "jarvis voice assistant"}, "auto"),

    # ── shell ─────────────────────────────────────────────────────────────
    Case("shell", "run_shell", {"command": "echo hello"}, "auto"),

    # ── data_tools ────────────────────────────────────────────────────────
    Case("data_tools", "extract_data", {"text": "Call +1-555-1234 or email test@example.com", "extract": ["phone_numbers", "emails"]}, "auto"),

    # ── reminders ─────────────────────────────────────────────────────────
    Case("reminders", "add_reminder",  {"text": "jtest reminder", "when": "in 9999 minutes"}, "auto"),
    Case("reminders", "list_reminders", {},                              "auto"),

    # ── notes ─────────────────────────────────────────────────────────────
    Case("notes", "save_note",         {"content": "jtest note content"},   "auto"),
    Case("notes", "list_recent_notes", {},                                  "auto"),

    # ── health ────────────────────────────────────────────────────────────
    Case("health", "quick_health_check", {}, "auto"),

    # ── expense ───────────────────────────────────────────────────────────
    Case("expense", "log_expense",     {"description": "coffee", "amount": 5, "category": "food"}, "auto"),
    Case("expense", "monthly_summary", {},                              "auto"),

    # ── KEY-GATED ─────────────────────────────────────────────────────────
    Case("weather", "get_weather",  {"city": "Delhi"},                  "key_gated:OPENWEATHER_API_KEY"),
    Case("weather", "get_forecast", {"city": "Delhi"},                  "key_gated:OPENWEATHER_API_KEY"),
    Case("news",    "get_news",     {"query": "technology"},            "key_gated:NEWS_API_KEY"),
    Case("stocks",  "stock_quote",  {"symbol": "AAPL"},                 "key_gated:STOCK_API_KEY"),
    Case("github",  "list_notifications", {},                           "key_gated:GITHUB_TOKEN"),
    Case("slack",   "list_channels", {},                                "key_gated:SLACK_BOT_TOKEN"),
    Case("home_assistant", "ha_list_devices", {},                       "key_gated:HA_BASE_URL"),
    Case("calendar", "get_schedule", {"date": "today"},                 "key_gated:GOOGLE_CREDENTIALS_FILE"),

    # ── SCHEMA ONLY (side effects / hardware / destructive) ───────────────
    Case("email",         "send_email",      {}, "schema"),
    Case("messaging",     "send_whatsapp",   {}, "schema"),
    Case("slack",         "send_message",    {}, "schema"),
    Case("discord",       "send_message",    {}, "schema"),
    Case("system_power",  "shutdown",        {}, "schema"),
    Case("computer_use",  "move_mouse",      {}, "schema"),
    Case("smarthome",     "control_lights",  {}, "schema"),
    Case("browser",       "open_url",        {}, "schema"),
    Case("apps",          "open_app",        {}, "schema"),
    Case("capture",       "start_recording", {}, "schema"),
    Case("routines",      "run_routine",     {}, "schema"),
    Case("music",         "play_music",      {}, "schema"),
    Case("dashboard",     "get_status",      {}, "schema"),
    Case("autoreply",     "enable_autoreply",{}, "schema"),
    Case("tickets",       "create_ticket",   {}, "schema"),
    Case("webhook",       "send_webhook",    {}, "schema"),
    Case("cicd",          "trigger_pipeline",{}, "schema"),
    Case("security_tools","port_scan",       {}, "schema"),
    Case("image_tools",   "resize_image",    {}, "schema"),
    Case("spreadsheet",   "read_spreadsheet",{}, "schema"),
    Case("documents",     "read_document",   {}, "schema"),
    Case("api_request",   "make_request",    {}, "schema"),
    Case("charts",        "create_chart",    {}, "schema"),
    Case("web_scraper",   "scrape_url",      {}, "schema"),
    Case("volume",        "set_volume",      {}, "schema"),
    Case("screen_vision", "describe_screen", {}, "schema"),
]


# ── Plugin loader ─────────────────────────────────────────────────────────────
PLUGIN_SPECS: dict[str, tuple[str, str]] = {
    "weather":        ("jarvis.plugins.weather",           "WeatherPlugin"),
    "music":          ("jarvis.plugins.music",             "MusicPlugin"),
    "browser":        ("jarvis.plugins.browser",           "BrowserPlugin"),
    "apps":           ("jarvis.plugins.apps",              "AppsPlugin"),
    "system_control": ("jarvis.plugins.system_control",    "SystemControlPlugin"),
    "email":          ("jarvis.plugins.email",             "EmailPlugin"),
    "files":          ("jarvis.plugins.files",             "FilesPlugin"),
    "timer":          ("jarvis.plugins.timer",             "TimerPlugin"),
    "memory":         ("jarvis.plugins.memory",            "MemoryPlugin"),
    "screen_vision":  ("jarvis.plugins.screen_vision",     "ScreenVisionPlugin"),
    "messaging":      ("jarvis.plugins.messaging",         "MessagingPlugin"),
    "datetime":       ("jarvis.plugins.datetime_plugin",   "DateTimePlugin"),
    "news":           ("jarvis.plugins.news",              "NewsPlugin"),
    "routines":       ("jarvis.plugins.routines",          "RoutinesPlugin"),
    "calendar":       ("jarvis.plugins.calendar_plugin",   "CalendarPlugin"),
    "smarthome":      ("jarvis.plugins.smarthome",         "SmartHomePlugin"),
    "dashboard":      ("jarvis.plugins.dashboard",         "DashboardPlugin"),
    "home_assistant": ("jarvis.plugins.home_assistant",    "HomeAssistantPlugin"),
    "reminders":      ("jarvis.plugins.reminders",         "RemindersPlugin"),
    "autoreply":      ("jarvis.plugins.autoreply",         "AutoreplyPlugin"),
    "tickets":        ("jarvis.plugins.tickets",           "TicketsPlugin"),
    "github":         ("jarvis.plugins.github",            "GitHubPlugin"),
    "stocks":         ("jarvis.plugins.stocks",            "StocksPlugin"),
    "notes":          ("jarvis.plugins.notes",             "NotesPlugin"),
    "health":         ("jarvis.plugins.health",            "HealthPlugin"),
    "webhook":        ("jarvis.plugins.webhook",           "WebhookPlugin"),
    "expense":        ("jarvis.plugins.expense",           "ExpensePlugin"),
    "slack":          ("jarvis.plugins.slack",             "SlackPlugin"),
    "discord":        ("jarvis.plugins.discord",           "DiscordPlugin"),
    "cicd":           ("jarvis.plugins.cicd",              "CICDPlugin"),
    "search":         ("jarvis.plugins.search",            "SearchPlugin"),
    "volume":         ("jarvis.plugins.volume",            "VolumePlugin"),
    "computer_use":   ("jarvis.plugins.computer_use",      "ComputerUsePlugin"),
    "shell":          ("jarvis.plugins.shell",             "ShellPlugin"),
    "utilities":      ("jarvis.plugins.utilities",         "UtilitiesPlugin"),
    "spreadsheet":    ("jarvis.plugins.spreadsheet",       "SpreadsheetPlugin"),
    "documents":      ("jarvis.plugins.documents",         "DocumentsPlugin"),
    "image_tools":    ("jarvis.plugins.image_tools",       "ImageToolsPlugin"),
    "api_request":    ("jarvis.plugins.api_request",       "ApiRequestPlugin"),
    "data_tools":     ("jarvis.plugins.data_tools",        "DataToolsPlugin"),
    "charts":         ("jarvis.plugins.charts",            "ChartsPlugin"),
    "capture":        ("jarvis.plugins.capture",           "CapturePlugin"),
    "system_power":   ("jarvis.plugins.system_power",      "SystemPowerPlugin"),
    "developer_tools":("jarvis.plugins.developer_tools",   "DeveloperToolsPlugin"),
    "security_tools": ("jarvis.plugins.security_tools",    "SecurityToolsPlugin"),
    "productivity":   ("jarvis.plugins.productivity",      "ProductivityPlugin"),
    "web_scraper":    ("jarvis.plugins.web_scraper",       "WebScraperPlugin"),
    "monitor":        ("jarvis.plugins.monitor",           "MonitorPlugin"),
    "notify":         ("jarvis.plugins.notify",            "NotifyPlugin"),
}


def _load_plugin(name: str) -> tuple[Any | None, str]:
    """Import and instantiate a plugin. Returns (instance, error_msg)."""
    spec = PLUGIN_SPECS.get(name)
    if not spec:
        return None, "Not in PLUGIN_SPECS"
    module_path, class_name = spec
    try:
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            mod = importlib.import_module(module_path)
        cls = getattr(mod, class_name)
        return cls(), ""
    except ImportError as e:
        return None, f"ImportError: {e}"
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"


def _call_with_timeout(plugin: Any, tool: str, args: dict, timeout: float = 10.0) -> tuple[str, Exception | None]:
    """Call plugin.run() in a thread. Returns (result, exception)."""
    result_box: list = [None]
    exc_box: list = [None]

    def _target():
        try:
            result_box[0] = plugin.run(tool, args)
        except Exception as e:
            exc_box[0] = e

    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return "", TimeoutError(f"Timed out after {timeout}s")
    return result_box[0] or "", exc_box[0]


_FAIL_PATTERNS = (
    "error", "exception", "failed", "invalid", "not found",
    "unavailable", "could not", "unable to", "traceback",
    "permission denied", "unknown operation", "unknown tool", "unknown timezone",
)

def _is_fail(result: str) -> bool:
    low = result.lower()
    return any(p in low for p in _FAIL_PATTERNS)


# ── Plugin cache (one instance per plugin across all cases) ───────────────────
_plugin_cache: dict[str, Any] = {}
_plugin_errors: dict[str, str] = {}


def _get_plugin(name: str, do_startup: bool) -> tuple[Any | None, str]:
    if name in _plugin_errors:
        return None, _plugin_errors[name]
    if name in _plugin_cache:
        return _plugin_cache[name], ""
    inst, err = _load_plugin(name)
    if err:
        _plugin_errors[name] = err
        return None, err
    if do_startup:
        try:
            inst.startup()
        except Exception as e:
            pass  # startup failures are non-fatal; plugin may still work
    _plugin_cache[name] = inst
    return inst, ""


# ── Schema check ──────────────────────────────────────────────────────────────
def _schema_check(name: str) -> Result:
    inst, err = _get_plugin(name, do_startup=False)
    if err:
        return Result(name, "(import)", "FAIL", err)
    try:
        tools = inst.tools()
        return Result(name, "(schema)", "SCHEMA", f"{len(tools)} tools defined")
    except Exception as e:
        return Result(name, "(schema)", "FAIL", str(e))


# ── Run one case ──────────────────────────────────────────────────────────────
def _run_case(case: Case) -> Result:
    mode = case.mode

    # ── SCHEMA ────────────────────────────────────────────────────────────
    if mode == "schema":
        return _schema_check(case.plugin)

    # ── KEY-GATED ─────────────────────────────────────────────────────────
    if mode.startswith("key_gated:"):
        env_var = mode.split(":", 1)[1]
        if not os.environ.get(env_var):
            return Result(case.plugin, case.tool, "NO_KEY", f"{env_var} not set")
        # fall through to auto logic

    # ── AUTO / KEY-GATED run ──────────────────────────────────────────────
    inst, err = _get_plugin(case.plugin, do_startup=case.startup)
    if err:
        return Result(case.plugin, case.tool, "FAIL", err)

    result, exc = _call_with_timeout(inst, case.tool, case.args)

    if exc:
        short = str(exc)[:120]
        return Result(case.plugin, case.tool, "FAIL", short)

    if not isinstance(result, str):
        result = str(result)

    if _is_fail(result):
        return Result(case.plugin, case.tool, "FAIL", result[:120])

    return Result(case.plugin, case.tool, "PASS", result[:80].replace("\n", " "))


# ── Main ──────────────────────────────────────────────────────────────────────
def main() -> int:
    print()
    print("=" * 60)
    print(f"  JARVIS FEATURE CHECK  —  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print("=" * 60)

    results: list[Result] = []

    for case in CASES:
        r = _run_case(case)
        results.append(r)

        tag = f"[{r.status:<6}]"
        line = f"{_col(r.status, tag)} {r.plugin:<18} {r.tool:<25}  {r.detail}"
        print(line)

    # ── Summary ───────────────────────────────────────────────────────────
    counts = {"PASS": 0, "FAIL": 0, "NO_KEY": 0, "SKIP": 0, "SCHEMA": 0}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1

    print()
    print("=" * 60)
    summary = "  Results: "
    for status, count in counts.items():
        summary += f"{_col(status, str(count) + ' ' + status)}  |  "
    print(summary.rstrip("  |  "))
    print("=" * 60)
    print()

    fails = [r for r in results if r.status == "FAIL"]
    if fails:
        print(_col("FAIL", "FAILURES:"))
        for r in fails:
            print(f"  {r.plugin}.{r.tool}: {r.detail}")
        print()
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
