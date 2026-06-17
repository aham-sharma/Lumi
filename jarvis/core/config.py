"""
jarvis/core/config.py - Load and expose config.yaml settings.
"""
from __future__ import annotations
import copy
import os
from pathlib import Path

_DEFAULTS = {
    "ai":       {"model": "gemini-2.5-flash", "max_tokens": 200, "max_history": 12},
    "tts":      {"engine": "kokoro", "edge_voice": "en-GB-RyanNeural", "kokoro_voice": "af_bella", "pyttsx3_rate": 170,
                 "max_chars": 400},
    "stt":      {
        "engine": "whisper", "whisper_model": "tiny",
        "groq_model": "whisper-large-v3-turbo",
        "language": "",
        "noise_suppression_enabled": True,
        "mic_gain_factor": 1.0,
        "context_prompt": (
            "Jarvis AI assistant. Commands: play music, open Chrome, Firefox, Edge, Spotify, Discord, "
            "WhatsApp, Telegram, VS Code, Steam, NVIDIA Control Panel, GeForce Experience, Lenovo Vantage, "
            "set timer, check weather, send email, take screenshot, search the web, remember notes, "
            "control the computer. Speaker may use Indian English or Hinglish."
        ),
        "energy_floor": 500, "energy_ceiling": 4000,
        "pause_threshold": 0.5, "listen_timeout": 4,
        "phrase_threshold": 0.3, "phrase_time_limit": 8,
        "non_speaking_duration": 0.8,
        "max_retries": 3, "retry_delay": 0.4,
        "energy_multiplier": 0.85,
        "dynamic_energy_adjustment_damping": 0.15,
        "dynamic_energy_ratio": 1.5,
        "calibration_seconds": 2.0,
        "mic_settle_seconds": 0.25,
        "vad_post_speech_ms": 400,
        "recalibrate_interval_minutes": 15,
        "low_confidence_clarify": True,
        "streaming_vad_enabled": False,
    },
    "wake_word":   {"enabled": True, "keyword": "jarvis", "keywords": ["jarvis"],
                    "followup_retries": 3, "sensitivity": 0.5, "debounce_seconds": 1.5,
                    "tts_echo_window_s": 2.5, "sensitivity_decay_interval_s": 300,
                    "oww_threshold": 0.5, "oww_model": "hey_jarvis"},
    "user":        {"name": "Sir", "default_city": "Delhi", "timezone": "Asia/Kolkata"},
    "music":       {"volume_step": 0.1, "default_quality": "bestaudio/best"},
    "system":      {
        "screenshot_dir": "~/Pictures/Jarvis",
        "notes_file": "~/jarvis_notes.md",
        "log_file": "~/jarvis.log",
        "health_check_interval_seconds": 120,
        "min_disk_free_mb": 500,
        "gc_interval_minutes": 5,
        "processing_ack_delay_seconds": 5.0,
        "command_queue_depth": 10,
        "session_resume_window_s": 7200,
        "daily_restart_uptime_s": 43200,
        "min_free_disk_bytes": 500_000_000,
        "cpu_governor": "performance",
    },
    "cache":       {"enabled": True, "weather_ttl": 600, "time_ttl": 5, "cache_ttl_s": 300},
    "audio":       {"default_volume": 70},
    "network":     {"slow_api_threshold_s": 6.0, "wifi_watchdog_interval_s": 30},
    "dnd":         {"enabled": False, "start_hour": 23, "end_hour": 7, "volume_pct": 40},
    "display":     {"timeout_s": 300},
    "plugins":     {"enabled": [
        "datetime", "weather", "music", "browser", "apps",
        "system_control", "timer", "memory", "screen_vision",
        "email", "messaging", "files", "news", "routines",
        "calendar", "smarthome", "dashboard", "home_assistant",
        "reminders", "autoreply", "tickets", "volume",
    ]},
    "server":      {"enabled": False, "host": "0.0.0.0", "port": 8000},
    "notifications": {"ntfy_topic": ""},
    "screen_monitor": {
        "enabled": True,
        "interval_seconds": 2,
        "max_resolution": [1280, 720],
        "inject_context": False,
    },
    "autoreply":     {"enabled": True, "groups": {}},
    # Production settings
    "security": {
        "rate_limit_enabled": True,
        "max_requests_per_minute": 100,
        "api_key_required": False,
    },
    "metrics": {
        "enabled": True,
        "export_interval": 60,
        "prometheus_port": 9090,
    },
    "backup": {
        "enabled": True,
        "interval_hours": 24,
        "keep_count": 7,
        "path": "~/.jarvis/backups",
    },
    "retention": {
        "conversation_history_days": 30,
        "logs_days": 14,
    },
    "health_monitor": {
        "enabled": True,
        "cpu_threshold": 90,
        "memory_threshold_mb": 1024,
        "disk_threshold_gb": 5,
        "battery_threshold": 15,
    },
    "permissions": {
        "send_email": {"require_confirmation": True},
        "send_whatsapp": {"require_confirmation": True},
        "send_telegram": {"require_confirmation": True},
        "push_notification": {"require_confirmation": False},
        "send_webhook": {"require_confirmation": True},
        "power_shutdown": {"require_confirmation": True},
        "power_restart": {"require_confirmation": True},
    },
}

_ENV_ALIASES = {
    "OPENWEATHER_API_KEY": ("OPENWEATHERMAP_API_KEY",),
}


class _Config:
    def __init__(self):
        self._data = copy.deepcopy(_DEFAULTS)
        self._loaded_path: Path | None = None
        self._load()

    def _load(self):
        try:
            import yaml
            for p in [
                Path(__file__).parent.parent / "config" / "config.yaml",
                Path.home() / ".jarvis" / "config.yaml",
            ]:
                if p.exists():
                    with open(p, encoding="utf-8") as f:
                        overrides = yaml.safe_load(f) or {}
                    self._merge(self._data, overrides)
                    self._loaded_path = p
                    break
        except ImportError:
            pass

    @staticmethod
    def _merge(base: dict, over: dict):
        for k, v in over.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                _Config._merge(base[k], v)
            else:
                base[k] = v

    def __getitem__(self, key): return self._data[key]

    def get(self, *keys, default=None):
        d = self._data
        for k in keys:
            if not isinstance(d, dict):
                return default
            d = d.get(k, default)
        return d

    def get_env(self, key: str, default: str = "") -> str:
        """Read an env var using the canonical name first, then known aliases."""
        value = os.getenv(key)
        if value:
            return value
        for alias in _ENV_ALIASES.get(key, ()):
            alias_value = os.getenv(alias)
            if alias_value:
                return alias_value
        return default

    def set(self, *keys, value):
        """Set a nested config value in memory."""
        if not keys:
            raise ValueError("At least one config key is required")
        d = self._data
        for key in keys[:-1]:
            next_value = d.get(key)
            if not isinstance(next_value, dict):
                next_value = {}
                d[key] = next_value
            d = next_value
        d[keys[-1]] = value

    def save(self, path: Path | None = None) -> Path:
        """Persist the current config data to YAML."""
        try:
            import yaml
        except ImportError as exc:
            raise RuntimeError("PyYAML is required to save config") from exc

        target = path or self._loaded_path or (Path(__file__).parent.parent / "config" / "config.yaml")
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            yaml.safe_dump(self._data, f, sort_keys=False, allow_unicode=False)
        self._loaded_path = target
        return target

    def validate(self) -> list[str]:
        """Return non-fatal config validation warnings."""
        issues: list[str] = []

        enabled_plugins = self.get("plugins", "enabled", default=[])
        if enabled_plugins is not None and not isinstance(enabled_plugins, list):
            issues.append("plugins.enabled must be a list of plugin names")

        port = self.get("server", "port", default=8000)
        if not isinstance(port, int) or not (1 <= port <= 65535):
            issues.append("server.port must be an integer between 1 and 65535")

        tts_engine = self.get("tts", "engine", default="kokoro")
        if tts_engine not in {"kokoro", "edge", "pyttsx3"}:
            issues.append("tts.engine must be one of: kokoro, edge, pyttsx3")

        wake_enabled = self.get("wake_word", "enabled", default=True)
        if not isinstance(wake_enabled, bool):
            issues.append("wake_word.enabled must be a boolean")

        return issues


cfg = _Config()

# ── Spec-required audit constants ───────────────────────────────────────────────
# These are module-level names so external code can import and inspect them
# without having to know the nested config key paths.
WAKE_SENSITIVITY     = float(cfg.get("wake_word", "sensitivity",        default=0.5))
WAKE_COOLDOWN_S      = float(cfg.get("wake_word", "debounce_seconds",   default=1.5))
MIN_AUDIO_DURATION_S = float(cfg.get("stt",       "min_audio_duration", default=0.4))
MAX_AUDIO_DURATION_S = float(cfg.get("stt",       "max_audio_duration", default=25.0))
MIN_AUDIO_RMS        = int  (cfg.get("stt",       "min_audio_rms",      default=100))
STT_LANGUAGE         = str  (cfg.get("stt",       "language",           default="en") or "en")
STT_TIMEOUT_S        = int  (cfg.get("stt",       "listen_timeout",     default=8))
GEMINI_TIMEOUT_S     = int  (cfg.get("ai",        "gemini_timeout",     default=12))
MAX_HISTORY_TURNS    = int  (cfg.get("ai",        "max_history",        default=20))
PLUGIN_TIMEOUT_S     = float(cfg.get("ai",        "plugin_timeout",     default=10.0))
VAD_SILENCE_MS       = int  (cfg.get("stt",       "vad_silence_ms",     default=500))
AUDIO_BUFFER_FRAMES  = int  (cfg.get("stt",       "audio_buffer_frames",default=2048))
TTS_SILENCE_PAD_MS   = int  (cfg.get("tts",       "silence_pad_ms",     default=80))
DASHBOARD_PORT       = int  (cfg.get("server",    "port",               default=8080))
DASHBOARD_TOKEN      = str  (cfg.get("server",    "token",              default="change_me"))
LOG_MAX_BYTES        = int  (cfg.get("system",    "log_max_bytes",      default=2_000_000))
LOG_BACKUP_COUNT     = int  (cfg.get("system",    "log_backup_count",   default=3))

# ── Second-pass audit constants ────────────────────────────────────────────────
NOISE_SUPPRESSION_ENABLED  = bool (cfg.get("stt",     "noise_suppression_enabled", default=True))
MIC_GAIN_FACTOR            = float(cfg.get("stt",     "mic_gain_factor",           default=1.0))
DEFAULT_VOLUME             = int  (cfg.get("audio",   "default_volume",            default=70))
SLOW_API_THRESHOLD_S       = float(cfg.get("network", "slow_api_threshold_s",      default=6.0))
WIFI_WATCHDOG_INTERVAL_S   = int  (cfg.get("network", "wifi_watchdog_interval_s",  default=30))
SESSION_RESUME_WINDOW_S    = int  (cfg.get("system",  "session_resume_window_s",   default=7200))
DAILY_RESTART_UPTIME_S     = int  (cfg.get("system",  "daily_restart_uptime_s",    default=43200))
CACHE_TTL_S                = int  (cfg.get("cache",   "cache_ttl_s",               default=300))
MIN_FREE_DISK_BYTES        = int  (cfg.get("system",  "min_free_disk_bytes",        default=500_000_000))
DND_START_HOUR             = int  (cfg.get("dnd",     "start_hour",                default=23))
DND_END_HOUR               = int  (cfg.get("dnd",     "end_hour",                  default=7))
TIMEZONE                   = str  (cfg.get("user",    "timezone",                  default="Asia/Kolkata"))
TTS_MAX_CHARS              = int  (cfg.get("tts",     "max_chars",                 default=400))
DISPLAY_TIMEOUT_S          = int  (cfg.get("display", "timeout_s",                 default=300))
CPU_GOVERNOR               = str  (cfg.get("system",  "cpu_governor",              default="performance"))
WATCHDOG_TIMEOUT_S         = int  (cfg.get("system",  "watchdog_timeout_s",         default=45))
