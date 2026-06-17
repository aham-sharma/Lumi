# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Run

```bash
python -m jarvis.main
```

## Setup

1. `pip install -r requirements.txt`
2. Copy `.env.example` to `.env` and fill in API keys
3. Required env var: `GEMINI_API_KEY` (https://aistudio.google.com/app/apikey)
4. Strongly recommended: `GROQ_API_KEY` for STT (https://console.groq.com) — uses whisper-large-v3-turbo, ~200ms transcription

## Architecture

### Audio Pipeline (independent streams)
- **Microphone input** and **speaker output** are separate audio streams on Windows. Music (pygame) plays through output; Porcupine wake word and SpeechRecognition listen through input — they never conflict.
- **Wake word** (`jarvis/core/wake_word.py`): Porcupine runs in a persistent background thread from startup. On detection, sets a `threading.Event` that `main.py` waits on. Works mid-song, mid-response.
- **STT** (`jarvis/core/stt.py`): Groq Whisper (primary) or Google STT (fallback). Calibrates ambient noise once at startup. Pauses music before opening mic, resumes after. Filters hallucination patterns.
- **TTS** (`jarvis/core/tts.py`): Edge TTS (primary, configured in `config.yaml`) or pyttsx3 (fallback).

### AI Brain (`jarvis/core/ai.py`)
- Uses `google-genai` SDK (package: `google-genai`, NOT `google-generativeai`).
- Tool-calling loop: Gemini calls a plugin tool → plugin runs → result sent back → repeat (up to 10 iterations).
- Plugins register their tools at startup via `ai.register_plugin(plugin_instance)`.
- Conversation history stored in `state.conversation_history` as a list of `{"role": ..., "content": ...}`.
- System prompt is built at `SYSTEM_PROMPT` and appended with memory context at startup.
- Chat sessions are cached but automatically reset when the system prompt changes (e.g. on user switch).

### Memory & Learning (`jarvis/plugins/memory.py`)
Structured memory with two layers:
- **Facts** (`remember_fact` / `recall_facts` / `forget_fact`): Free-form key-value facts.
- **Preferences** (`learn_preference` / `get_preference` / `list_preferences` / `forget_preference`): Categorized preferences across 10 categories: `communication`, `work`, `personal`, `habits`, `people`, `food`, `music`, `health`, `hobbies`, `preferences`.
- `get_context_for_prompt()` injects facts + preferences into every AI system prompt.
- **Multi-user**: `enroll_user` / `switch_user` / `get_current_user` / `list_users` — each user has isolated facts and preferences. Chat session resets automatically on user switch.
- Voice identification note: True voice ID requires a separate speaker recognition service. Currently multi-user works via explicit "I'm [name]" / "switch to [name]" voice commands.

### Plugin System (`jarvis/plugins/`)
Every plugin inherits from `jarvis/core/plugin.py`'s `Plugin` base class:
- `name: str` — identifier
- `tools() -> list[dict]` — returns Anthropic-style tool definitions (name, description, `input_schema`)
- `run(tool_name, args) -> str` — executes the tool
- `startup()` / `shutdown()` — optional lifecycle hooks

To add a plugin: create it in `jarvis/plugins/`, add to `PLUGIN_MAP` in `main.py`, and add its name to `cfg.get("plugins", "enabled")` in `config.yaml`.

### State (`jarvis/core/state.py`)
Thread-safe `JarvisState` singleton providing:
- `conversation_history` — AI message log with max history truncation
- `cache_get/set` — TTL-based caching (weather, time)
- `active_timers` — named `threading.Timer` registry
- `caps` — capability flags set by plugins at startup (e.g. `groq_stt`, `edge_tts`)
- Music playback state, energy history for STT calibration

### Config (`jarvis/core/config.py`)
Defaults defined in `_DEFAULTS` dict. Override priority:
1. `config/config.yaml` in the repo
2. `~/.jarvis/config.yaml` in home directory

Config sections: `ai`, `tts`, `stt`, `wake_word`, `user`, `music`, `system`, `cache`, `plugins`, `server`, `notifications`.

### Config.yaml location
The `config/` directory may not exist by default. Create it alongside `jarvis/` if you need to override defaults:
```
jarvis/
  main.py
  core/
  plugins/
config/
  config.yaml   ← create this
.env
```

## Environment Variables

| Variable | Required | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | Yes | AI model |
| `GROQ_API_KEY` | No | STT (recommended) |
| `OPENWEATHER_API_KEY` | No | Weather |
| `NEWS_API_KEY` | No | News |
| `SMTP_EMAIL` / `SMTP_PASSWORD` | No | Email |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | No | Messaging |
| `PICOVOICE_ACCESS_KEY` | No | Wake word |
| `HUE_BRIDGE_IP` | No | Philips Hue |
| `HA_BASE_URL` / `HA_TOKEN` | No | Home Assistant |
