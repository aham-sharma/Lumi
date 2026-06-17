# Jarvis 🤖

> A modular, open-source AI voice assistant for Windows — powered by Google Gemini with offline Ollama fallback, wake word detection, 60+ plugins, and streaming TTS.

![Python](https://img.shields.io/badge/Python-3.11+-blue?logo=python&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-green)
![Platform](https://img.shields.io/badge/Platform-Windows-0078D6?logo=windows&logoColor=white)

---

## What is Jarvis?

Jarvis is a fully voice-controlled AI assistant that runs locally on your Windows PC. Just say **"Hey Jarvis"** and it wakes up, listens, thinks, and responds — all hands-free. It can open apps, play music, control smart home devices, send messages, manage files, write code, take screenshots, and much more through its **60+ plugin system**.

Under the hood, Jarvis uses **Google Gemini** as its primary AI brain with automatic **Ollama fallback** for offline/local operation. Speech recognition is handled by **Groq Whisper** (cloud, ~200ms) with Google STT as a backup. Text-to-speech uses **Kokoro** (local neural TTS, ~100ms) with Edge TTS and pyttsx3 as fallbacks. Wake word detection runs continuously via **OpenWakeWord**.

The entire system is designed for reliability: graceful shutdown, automatic crash recovery, memory watchdogs, WiFi monitoring, session persistence across restarts, and a web dashboard for remote monitoring. Every component has multiple fallback layers so Jarvis stays functional even when individual services go down.

---

## Features

- 🎤 **Always-on wake word** — "Hey Jarvis" detection runs in a background thread, even during music playback
- 🧠 **Gemini AI brain** with automatic Ollama/DeepSeek offline fallback
- 🔊 **Streaming TTS** — Jarvis starts speaking within ~500ms while the AI is still generating
- 🎵 **Music playback** — YouTube search & streaming via yt-dlp
- 💻 **Computer control** — open/close apps, take screenshots, mouse/keyboard automation
- 📧 **Email & messaging** — Gmail, WhatsApp (Twilio), Telegram, Discord, Slack
- 🏠 **Smart home** — Philips Hue lights, Home Assistant integration
- 📁 **File management** — create, read, move, delete files and folders
- 📊 **Documents** — generate Word, Excel, PowerPoint, PDF, and chart files
- 🔍 **Web search & scraping** — DuckDuckGo search, URL scraping, RSS feeds
- ⏰ **Timers, reminders & routines** — natural language time parsing
- 📝 **Notes & memory** — persistent SQLite memory with facts, preferences, and contacts
- 👥 **Multi-user support** — isolated memory per user with voice-triggered switching
- 🖥️ **Screen awareness** — active window context injected into AI prompts
- 🌐 **Web dashboard** — real-time system status, settings, and remote control via FastAPI
- 📈 **Proactive monitoring** — CPU, battery, calendar alerts, and morning greetings
- 🔒 **Security** — rate limiting, input sanitization, command approval for destructive actions
- 🔄 **Self-healing** — crash recovery, watchdog timers, automatic daily restart
- 🌍 **Translation** — free Google Translate integration (no API key needed)
- 🧮 **Developer tools** — Git operations, shell commands, code execution, CI/CD status

---

## Tech Stack

| Component | Technology | Notes |
|---|---|---|
| Language | Python 3.11+ | Async-ready, fully typed |
| Primary LLM | Google Gemini 2.5 Flash | Cloud, tool-calling, streaming |
| Offline LLM | Ollama (DeepSeek-R1) | Local fallback, auto-start |
| Speech Recognition | Groq Whisper Large v3 Turbo | ~200ms cloud transcription |
| Text-to-Speech | Kokoro ONNX / Edge TTS / pyttsx3 | Local (~100ms) → cloud → offline |
| Wake Word | OpenWakeWord | "Hey Jarvis", runs in background |
| Memory | SQLite (via custom ORM) | Facts, preferences, contacts |
| Audio I/O | PyAudio + pygame | Separate input/output streams |
| Computer Agent | PyAutoGUI + Gemini Vision | Mouse, keyboard, screen reading |
| API Framework | FastAPI + Uvicorn | Web dashboard & REST API |

---

## Prerequisites

- **Python 3.11+** (3.12 recommended)
- **Windows 10/11** (Linux support partial — some plugins are Windows-only)
- **Microphone** — required for voice interaction
- **ffmpeg** — required by yt-dlp for music streaming ([download](https://ffmpeg.org/download.html), add to PATH)
- **Ollama** *(optional)* — for offline AI fallback ([ollama.com](https://ollama.com))

---

## Installation

```bash
# 1. Clone the repository
git clone https://github.com/aham-sharma/jarvis.git
cd jarvis

# 2. Create a virtual environment
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux/macOS

# 3. Install dependencies
pip install -r requirements.txt

# 4. (Optional) Install Playwright for browser automation
playwright install chromium

# 5. Set up environment variables
copy .env.example .env
# Edit .env and add your API keys (at minimum: GEMINI_API_KEY)

# 6. Run Jarvis
python -m jarvis.main
```

> **Minimum setup:** Only `GEMINI_API_KEY` is required. Add `GROQ_API_KEY` for fast speech recognition. All other keys enable optional plugins.

---

## Usage

### Starting Jarvis

```bash
python -m jarvis.main
```

Jarvis will boot up, calibrate the microphone, run health checks, and announce **"JARVIS ready."** when it's listening.

### Wake Word

Say **"Hey Jarvis"** to activate. After responding, Jarvis stays awake for follow-up commands. Say **"go to sleep"** to return to wake word listening, or **"goodbye Jarvis"** to shut down completely.

### Example Voice Commands

| Category | Commands |
|---|---|
| **Apps** | "Open Chrome", "Close Spotify", "Open VS Code", "Open Settings" |
| **Music** | "Play Bohemian Rhapsody", "Pause the music", "Resume", "Stop" |
| **Web** | "Search for Python tutorials", "What's the weather in Delhi?" |
| **System** | "Take a screenshot", "What time is it?", "Set a timer for 5 minutes" |
| **Files** | "Create a file called notes.txt", "Read my notes", "Find PDF files" |
| **Email** | "Send an email to John", "Check my inbox" |
| **Smart Home** | "Turn on the living room lights", "Set lights to blue" |
| **Memory** | "Remember that my favorite color is blue", "What's my favorite color?" |
| **Productivity** | "Add a reminder for tomorrow at 9am", "Log expense: coffee $5" |
| **AI** | "Switch to DeepSeek", "Switch to Gemini" |

---

## Project Structure

```
jarvis/
├── main.py                    # Entry point, main loop, signal handling
├── __init__.py
├── requirements.txt           # Inner requirements (referenced by root)
├── config/                    # Runtime config overrides (config.yaml)
├── core/
│   ├── ai.py                  # Gemini/Ollama AI brain, tool-calling loop
│   ├── ai_prompt.py           # System prompt builder
│   ├── ai_settings.py         # AI model settings
│   ├── activity.py            # Action/activity log for dashboard
│   ├── approvals.py           # Confirmation for destructive actions
│   ├── audio.py               # Audio device detection
│   ├── bootstrap.py           # Plugin discovery and parallel loading
│   ├── config.py              # YAML config with defaults
│   ├── context.py             # Screen context monitor (active window)
│   ├── db.py                  # SQLite database layer
│   ├── health.py              # Startup health checks
│   ├── history.py             # Conversation history & undo
│   ├── led.py                 # LED status indicators (RPi)
│   ├── metrics.py             # Prometheus metrics export
│   ├── mood.py                # Sentiment/mood tracking
│   ├── permissions.py         # Action permission system
│   ├── plugin.py              # Plugin base class
│   ├── proactive.py           # Proactive notifications (CPU, battery)
│   ├── reliability.py         # Circuit breaker pattern
│   ├── screen_monitor.py      # Periodic screenshot capture
│   ├── security.py            # Input sanitization, rate limiting
│   ├── session.py             # Voice session state machine
│   ├── state.py               # Thread-safe global state singleton
│   ├── stt.py                 # Speech-to-text (Groq Whisper + fallbacks)
│   ├── system_status.py       # CPU temp, disk space helpers
│   ├── tts.py                 # Text-to-speech (Kokoro/Edge/pyttsx3)
│   ├── voice_id.py            # Voice identification (speaker recognition)
│   └── wake_word.py           # OpenWakeWord background listener
└── plugins/
    ├── api_request.py         # Make HTTP API requests
    ├── apps.py                # Open/close desktop applications
    ├── audio_recorder.py      # Record audio from microphone
    ├── autoreply.py           # Auto-reply to messages
    ├── browser.py             # Open URLs in browser
    ├── browser_auto.py        # Browser automation (Playwright)
    ├── calendar_plugin.py     # Google Calendar integration
    ├── capture.py             # Screenshot & webcam capture
    ├── charts.py              # Generate charts with matplotlib
    ├── cicd.py                # CI/CD pipeline status
    ├── computer_use.py        # Vision-guided mouse/keyboard
    ├── dashboard.py           # Web dashboard (FastAPI)
    ├── data_tools.py          # Data extraction & transformation
    ├── datetime_plugin.py     # Time, date, timezone conversion
    ├── developer_tools.py     # Git, code analysis tools
    ├── discord.py             # Discord webhook messaging
    ├── documents.py           # Word, PowerPoint generation
    ├── email.py               # Gmail SMTP send/receive
    ├── expense.py             # Expense tracking & reports
    ├── files.py               # File CRUD operations
    ├── github.py              # GitHub API (issues, PRs, repos)
    ├── health.py              # Health & wellness tracking
    ├── home_assistant.py      # Home Assistant integration
    ├── image_tools.py         # Image resize, convert, metadata
    ├── memory.py              # Persistent memory (facts, prefs, contacts)
    ├── messaging.py           # WhatsApp, Telegram, SMS
    ├── monitor.py             # Website/URL change monitoring
    ├── music.py               # YouTube music streaming
    ├── network_tools.py       # Ping, speed test, network info
    ├── news.py                # News headlines (NewsAPI)
    ├── notes.py               # Quick notes system
    ├── notify.py              # Desktop notifications (ntfy/plyer)
    ├── ocr_tools.py           # OCR text extraction
    ├── pdf_reader.py          # PDF reading & extraction
    ├── productivity.py        # Habits, journal, pomodoro
    ├── reminders.py           # Natural language reminders
    ├── routines.py            # Multi-step automation routines
    ├── run_code.py            # Execute Python/JS code
    ├── screen_recorder.py     # Screen recording
    ├── screen_vision.py       # Describe screen via Gemini Vision
    ├── search.py              # Web search (DuckDuckGo)
    ├── security_tools.py      # Port scanning, hash tools
    ├── self_learn.py          # Self-generating plugins
    ├── shell.py               # Shell command execution
    ├── slack.py               # Slack messaging
    ├── smarthome.py           # Philips Hue lights
    ├── spreadsheet.py         # Excel/CSV operations
    ├── stocks.py              # Stock quotes (Alpha Vantage)
    ├── system_control.py      # System info, processes, clipboard
    ├── system_power.py        # Shutdown, restart, sleep
    ├── tickets.py             # Issue/ticket tracking
    ├── timer.py               # Timers with voice alerts
    ├── translation.py         # Text translation
    ├── utilities.py           # Calculator, password gen, encoding
    ├── volume.py              # System volume control
    ├── weather.py             # Weather & forecast
    ├── web_scraper.py         # URL scraping
    ├── webhook.py             # Webhook sending (IFTTT, Zapier)
    └── window_manager.py      # Window arrange, snap, focus
```

---

## Plugins

Jarvis uses a modular plugin system. Each plugin provides one or more **tools** that the AI can call. To add a plugin: create it in `jarvis/plugins/`, add to `PLUGIN_SPECS` in `bootstrap.py`, and enable it in `config.yaml`.

| Plugin | What It Does | Setup Required |
|---|---|---|
| `weather` | Current weather & forecast | `OPENWEATHER_API_KEY` |
| `music` | YouTube music streaming | `yt-dlp` + `ffmpeg` in PATH |
| `browser` | Open URLs in default browser | None |
| `apps` | Open/close any desktop app | None |
| `system_control` | System info, processes, clipboard | None |
| `email` | Send/receive Gmail | `SMTP_EMAIL` + `SMTP_PASSWORD` |
| `files` | File CRUD, search, notes | None |
| `timer` | Set/cancel timers | None |
| `memory` | Remember facts, preferences, contacts | None (SQLite) |
| `screen_vision` | Describe what's on screen | `GEMINI_API_KEY` |
| `messaging` | WhatsApp, Telegram, SMS | Twilio / Telegram keys |
| `datetime` | Time, date, timezone conversion | None |
| `news` | News headlines by topic | `NEWS_API_KEY` |
| `routines` | Multi-step automation | None |
| `calendar` | Google Calendar events | Google OAuth credentials |
| `smarthome` | Philips Hue light control | `HUE_BRIDGE_IP` |
| `dashboard` | Web UI for monitoring | None (runs on port 8080) |
| `home_assistant` | Home Assistant devices | `HA_BASE_URL` + `HA_TOKEN` |
| `reminders` | Natural language reminders | None |
| `autoreply` | Auto-respond to messages | Twilio keys |
| `tickets` | Issue/ticket management | None |
| `github` | GitHub repos, issues, PRs | `GITHUB_TOKEN` |
| `stocks` | Stock price quotes | `STOCK_API_KEY` |
| `notes` | Quick note-taking | None |
| `health` | Health tracking | None |
| `webhook` | Send webhooks (IFTTT, Zapier) | `IFTTT_KEY` / webhook URL |
| `expense` | Expense tracking & reports | None (SQLite) |
| `slack` | Slack messaging | `SLACK_BOT_TOKEN` |
| `discord` | Discord webhooks | `DISCORD_WEBHOOK_URL` |
| `cicd` | CI/CD pipeline status | `GITHUB_TOKEN` |
| `search` | Web search (DuckDuckGo) | None |
| `volume` | System volume control | None |
| `computer_use` | Vision-guided mouse/keyboard | `GEMINI_API_KEY` |
| `shell` | Run shell commands | None |
| `utilities` | Calculator, passwords, encoding | None |
| `spreadsheet` | Excel/CSV read/write | None |
| `documents` | Word/PowerPoint generation | None |
| `image_tools` | Image resize, convert, metadata | None |
| `charts` | Chart generation (matplotlib) | None |
| `capture` | Screenshot & webcam capture | None |
| `developer_tools` | Git operations, code tools | None |
| `security_tools` | Port scan, hash, encryption | None |
| `productivity` | Habits, journal, pomodoro | None |
| `web_scraper` | Scrape URLs for content | None |
| `monitor` | Monitor URLs for changes | None |
| `notify` | Desktop notifications | None |
| `translation` | Text translation | None |
| `network_tools` | Ping, speed test, network info | None |
| `browser_auto` | Browser automation (Playwright) | `playwright install chromium` |
| `pdf_reader` | Read PDF files | None |
| `ocr_tools` | OCR text extraction | Tesseract installed |
| `screen_recorder` | Record screen video | None |
| `audio_recorder` | Record audio | None |
| `run_code` | Execute Python/JS code | None |
| `self_learn` | Self-generate new plugins | `GEMINI_API_KEY` |
| `window_manager` | Arrange/snap windows | None |
| `api_request` | Make HTTP API requests | None |
| `data_tools` | Extract emails, phones, etc. | None |
| `system_power` | Shutdown, restart, sleep | None |

---

## Offline Mode

Jarvis supports fully offline operation through **Ollama**:

1. Install Ollama from [ollama.com](https://ollama.com)
2. Pull a model: `ollama pull deepseek-r1:14b`
3. Jarvis auto-detects Ollama at startup and uses it as a fallback

When Gemini is unavailable (network down, rate limited, or quota exceeded), Jarvis automatically switches to Ollama and starts a **recovery monitor** that probes Gemini periodically. When Gemini comes back, Jarvis switches back automatically and announces it.

You can also switch manually by voice:
- *"Switch to DeepSeek"* — use local Ollama
- *"Switch to Gemini"* — use cloud Gemini

---

## Contributing

Contributions are welcome! Jarvis is a personal project that grew organically, and there's plenty of room for improvement.

1. **Fork** the repository
2. **Create a branch** for your feature (`git checkout -b feature/amazing-thing`)
3. **Commit** your changes (`git commit -m "Add amazing thing"`)
4. **Push** to your branch (`git push origin feature/amazing-thing`)
5. **Open a Pull Request**

Please ensure your code follows the existing style (4-space indentation, docstrings on public functions).

---

## License

MIT License © 2025 [Aham Sharma](https://github.com/aham-sharma)

See [LICENSE](LICENSE) for full text.
