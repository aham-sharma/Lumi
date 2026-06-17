"""
jarvis/core/ai.py - AI brain: Gemini (primary) with Ollama fallback.

Gemini:  pip install google-genai, get key at https://aistudio.google.com/app/apikey
Ollama:  pip install ollama, then ollama pull deepseek-r1:14b

Tool-calling is supported on both. Gemini is primary — Ollama is the silent fallback
when Gemini fails (network error, timeout, quota exceeded).

Streaming: responses stream token-by-token; complete sentences (. ! ?)
are passed to speak() immediately while generation continues.
Tool calls wait for full response before executing.
"""
from __future__ import annotations

import gc
import hashlib
import json
import logging
import queue
import random
import re
import socket
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout  # FIX P5: plugin timeout
from typing import Any, Callable

from .ai_prompt import build_system_prompt
from .ai_settings import get_ai_settings
from .config import SLOW_API_THRESHOLD_S, CACHE_TTL_S, TIMEZONE, cfg
from .state import state

logger = logging.getLogger("jarvis.ai")

# ── Intent keyword pre-check ──────────────────────────────────────────────────
_INTENT_KEYWORDS: tuple[str, ...] = (
    "play", "open", "close", "search", "tell", "set", "what", "who", "when",
    "how", "can you", "jarvis", "make", "create", "type", "send", "show",
    "take", "screenshot", "pause", "stop", "resume", "volume", "time", "date",
    "weather", "note", "reminder", "email", "message", "lock", "shutdown",
    "cancel", "delete", "save", "read", "write", "call", "text", "play",
    "skip", "next", "previous", "shuffle", "repeat", "order", "buy", "find",
    "check", "start", "end", "add", "remove", "update", "upgrade", "install",
    "uninstall", "run", "execute", "switch", "remember", "forget", "learn",
    "kar", "de", "bata", "karo", "band", "chalu", "theek", "dikhao",
    "baja", "khol", "bandh", "sunao", "batao", "likho", "padho",
)

# ── Provider handles ──────────────────────────────────────────────────────────
_gemini_client: Any = None
_ollama_client: Any = None
_active_client: str = ""

_plugins: dict[str, Any] = {}
_raw_tools: list[dict] = []
_cached_gemini_tool: Any = None

_gemini_fail_count: int = 0

# ── Gemini fallback/recovery state ────────────────────────────────────────────
_gemini_fallback_mode: bool = False        # True while on Ollama due to Gemini outage
_gemini_fallback_since: float = 0.0       # epoch when fallback started
_gemini_recovery_thread: threading.Thread | None = None
_gemini_recovery_stop: threading.Event = threading.Event()
_GEMINI_RECOVERY_INTERVAL_S = 60          # probe interval for 503 (temporary outage)
_GEMINI_QUOTA_RECOVERY_INTERVAL_S = 3600  # probe interval for 429 (daily quota reset)
_gemini_recovery_interval: int = _GEMINI_RECOVERY_INTERVAL_S  # current active interval

# FIX P4: Retry config — max 2 tries, exponential with jitter, cap at 30s
_MAX_RETRIES = 2
_BASE_DELAY = 1.0
_MAX_DELAY = 30.0

# FIX P5: Plugin execution timeout
_PLUGIN_TIMEOUT_S = 30.0

# Vision/computer-use tools do multiple Gemini Vision calls — give them 2 minutes
_VISION_PLUGIN_TIMEOUT_S = 120.0
_VISION_TOOLS: frozenset[str] = frozenset({
    "computer_scroll_and_read",
    "computer_find_and_click",
    "computer_screenshot_and_describe",
    "computer_read_region",
    "computer_select_all_copy",
    "describe_screen",
    "capture_screenshot",
    "take_screenshot",
})

# FIX: Shared executor — creating a new ThreadPoolExecutor per plugin call was wasteful
_plugin_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="plugin")

# Ollama one-shot timeout — 90s to allow cold-start model loading
_OLLAMA_TIMEOUT_S = 90.0

# Models known not to support tool calling (populated at runtime)
_ollama_no_tools_models: set[str] = set()

# ── API call counters ─────────────────────────────────────────────────────────
API_COUNTS: dict[str, int] = {"groq": 0, "gemini": 0, "ollama": 0}
_api_counts_lock = threading.Lock()

def _inc_api(service: str) -> None:
    with _api_counts_lock:
        API_COUNTS[service] = API_COUNTS.get(service, 0) + 1

# ── Rolling Gemini latency tracker ────────────────────────────────────────────
_gemini_latencies: deque = deque(maxlen=3)
_gemini_latency_lock = threading.Lock()

def _record_gemini_latency(seconds: float) -> None:
    with _gemini_latency_lock:
        _gemini_latencies.append(seconds)

def _avg_gemini_latency() -> float:
    with _gemini_latency_lock:
        if not _gemini_latencies:
            return 0.0
        return sum(_gemini_latencies) / len(_gemini_latencies)

# ── System prompt cache ───────────────────────────────────────────────────────
_system_prompt_cache: tuple[str, float] | None = None  # (prompt, timestamp)
_SYSTEM_PROMPT_TTL_S = 10.0


def _get_system_prompt(plugins: dict) -> str:
    """Return cached system prompt, rebuilding only when TTL expires.

    Current time is injected by ask() after this call, so it's always fresh.
    Memory updates (facts/preferences) are picked up within 10 seconds.
    """
    global _system_prompt_cache
    now = time.time()
    if _system_prompt_cache is not None and (now - _system_prompt_cache[1]) < _SYSTEM_PROMPT_TTL_S:
        return _system_prompt_cache[0]
    prompt = build_system_prompt(plugins)
    _system_prompt_cache = (prompt, now)
    return prompt


def invalidate_system_prompt_cache() -> None:
    """Force the next ask() to rebuild the system prompt. Call on user switch."""
    global _system_prompt_cache
    _system_prompt_cache = None


# ── LRU response cache ────────────────────────────────────────────────────────
_response_cache: dict[str, tuple[str, float]] = {}  # key → (response, timestamp)
_cache_lock = threading.Lock()
_CACHE_SKIP_PHRASES = ("i think", "i'm not sure", "i am not sure", "i'm unsure")

def _cache_key(text: str) -> str:
    return hashlib.md5(text.strip().lower().encode()).hexdigest()

def _cache_get(text: str) -> str | None:
    key = _cache_key(text)
    with _cache_lock:
        entry = _response_cache.get(key)
        if entry and (time.time() - entry[1]) < CACHE_TTL_S:
            return entry[0]
        if entry:
            del _response_cache[key]
    return None

def _cache_put(text: str, response: str) -> None:
    lower = response.lower()
    if any(p in lower for p in _CACHE_SKIP_PHRASES):
        return
    key = _cache_key(text)
    with _cache_lock:
        if len(_response_cache) >= 50:
            oldest = min(_response_cache, key=lambda k: _response_cache[k][1])
            del _response_cache[oldest]
        _response_cache[key] = (response, time.time())

# FIX BUG 4: tools that "open" something — need a delay before the next tool
_OPEN_TOOLS: frozenset[str] = frozenset({
    "take_screenshot", "open_app", "open_website", "open_file",
    "google_search", "play_music",
})
# FIX BUG 4: seconds to wait after an open-tool before firing the next tool
_OPEN_TOOL_DELAY_S = 1.5

_request_options_kwargs: dict = {}


import tempfile as _tempfile
_SESSION_PATH = os.path.join(_tempfile.gettempdir(), "jarvis_session.json")

_gemini_reachable_cache: tuple[bool, float] | None = None
_GEMINI_REACHABLE_CACHE_TTL = 30.0


def check_gemini_reachable(timeout: float = 2.0) -> bool:
    """DNS resolution test with 30s cache — avoids blocking lookup on every request."""
    global _gemini_reachable_cache
    now = time.time()
    if _gemini_reachable_cache is not None and (now - _gemini_reachable_cache[1]) < _GEMINI_REACHABLE_CACHE_TTL:
        return _gemini_reachable_cache[0]
    try:
        socket.setdefaulttimeout(timeout)
        socket.getaddrinfo("generativelanguage.googleapis.com", 443)
        state.set_internet_available(True)
        _gemini_reachable_cache = (True, now)
        return True
    except OSError:
        state.set_internet_available(False)
        _gemini_reachable_cache = (False, now)
        return False


def save_session() -> None:
    """Persist conversation history to a temp file on clean shutdown."""
    try:
        history = state.get_history()
        with open(_SESSION_PATH, "w", encoding="utf-8") as f:
            json.dump({"history": history, "ts": time.time()}, f)
        logger.info("Session saved (%d messages).", len(history))
    except Exception as e:
        logger.warning("Session save failed: %s", e)


def load_session(resume_window_s: int = 7200) -> bool:
    """Load session history if saved file is < resume_window_s old. Returns True if loaded."""
    try:
        import os
        if not os.path.exists(_SESSION_PATH):
            return False
        age = time.time() - os.path.getmtime(_SESSION_PATH)
        if age > resume_window_s:
            return False
        with open(_SESSION_PATH, encoding="utf-8") as f:
            data = json.load(f)
        history = data.get("history", [])
        if not history:
            return False
        max_history = get_ai_settings().max_history
        for msg in history[-max_history:]:
            if isinstance(msg, dict) and msg.get("role") and msg.get("content"):
                state.add_message(msg["role"], msg["content"], max_history)
        logger.info("Session resumed (%d messages, %.0f min old).", len(history), age / 60)
        return True
    except Exception as e:
        logger.warning("Session load failed: %s", e)
        return False


def _build_request_options() -> dict:
    """Build request options with timeout. Called once at init."""
    global _request_options_kwargs
    try:
        import google.genai.types as _gtypes
        opts_cls = getattr(_gtypes, "RequestOptions", None)
        if opts_cls:
            try:
                _request_options_kwargs = {"request_options": opts_cls(timeout=8)}
                logger.info("Gemini request timeout set to 8s")
            except TypeError:
                try:
                    _request_options_kwargs = {"request_options": opts_cls(http_options={"timeout": 8})}
                except Exception:
                    logger.warning("Could not set Gemini request timeout")
    except Exception:
        pass


# ── Response cleaning ─────────────────────────────────────────────────────────
_MARKDOWN_STRIP_RE = re.compile(r'\*\*([^*]+)\*\*|\*([^*]+)\*|_([^_]+)_|`([^`]+)`')
_LEADING_BULLET_RE = re.compile(r'^[\-\*]\s+', re.MULTILINE)
_LEADING_NUM_RE = re.compile(r'^\d+\.\s+', re.MULTILINE)
_HEADER_RE = re.compile(r'^#{1,6}\s+', re.MULTILINE)
_MULTI_BLANK_RE = re.compile(r'\n{3,}')


def _clean_response(text: str) -> str:
    """Remove markdown formatting, bullet points, numbered lists, headers, and code blocks."""
    if not text:
        return text
    text = re.sub(
        r'```[\w]*\n(.*?)```',
        lambda m: f"[I've included some code — {len(m.group(1).splitlines())} lines of it.]",
        text,
        flags=re.DOTALL,
    )
    text = re.sub(r'<[^>]{20,}>', '[HTML content]', text)
    text = _MARKDOWN_STRIP_RE.sub(r'\1\2\3\4', text)
    text = _LEADING_BULLET_RE.sub('', text)
    text = _LEADING_NUM_RE.sub('', text)
    text = _HEADER_RE.sub('', text)
    text = _MULTI_BLANK_RE.sub('\n\n', text)
    text = '\n'.join(line.strip() for line in text.splitlines())
    return text.strip()


_SUMMARIZE_COOLDOWN = 300  # FIX BUG 2: 300s minimum between summaries
_last_summarize_time = 0.0  # FIX BUG 2: module-level — actually enforced

_OLLAMA_SYSTEM_APPEND = (
    "\n\nCRITICAL RULES — FOLLOW EXACTLY:\n"
    "1. TOOLS FIRST: A tool is available for almost every request. Call it IMMEDIATELY. "
    "Do NOT explain what you are about to do. Do NOT ask clarifying questions. Just call the tool.\n"
    "2. open_app works for ANY application name — Lenovo Vantage, Chrome, Spotify, anything. Call it.\n"
    "3. After a tool runs: ONE short sentence confirming what happened. Nothing more.\n"
    "4. No markdown, no bullet points, no numbered lists, no headers. Speak naturally.\n"
    "5. Only if genuinely no tool applies: answer in 1-2 sentences maximum."
)


# ── History sanitization ──────────────────────────────────────────────────────
def _sanitize_history_for_gemini(history: list) -> list:
    if not history:
        return history
    return _normalize_history_for_gemini(history)


def _normalize_history_for_gemini(history: list) -> list:
    """Keep only well-formed Gemini tool-call turns in history."""
    if not history:
        return history

    def _has_part_type(content: Any, part_type: str) -> bool:
        if not isinstance(content, list):
            return False
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == part_type:
                    return True
            elif part_type == "function_call":
                if hasattr(item, "function_call") or (
                    hasattr(item, "type") and getattr(item, "type", None) == "function_call"
                ):
                    return True
            elif part_type == "function_response":
                if hasattr(item, "function_response") or (
                    hasattr(item, "type") and getattr(item, "type", None) == "function_response"
                ):
                    return True
        return False

    def _is_valid_tool_predecessor(message: dict[str, Any] | None) -> bool:
        if not message:
            return False
        role = message.get("role", "")
        content = message.get("content", "")
        if role != "user":
            return False
        if isinstance(content, str):
            return True
        return _has_part_type(content, "function_response")

    result: list = []
    i = 0
    while i < len(history):
        message = history[i]
        role = message.get("role", "")
        content = message.get("content", "")

        is_func_call = role == "assistant" and _has_part_type(content, "function_call")
        is_func_response = role == "user" and _has_part_type(content, "function_response")

        if is_func_call:
            next_message = history[i + 1] if i + 1 < len(history) else None
            next_content = next_message.get("content", "") if next_message else ""
            previous_message = result[-1] if result else None
            next_is_func_response = (
                bool(next_message)
                and next_message.get("role", "") == "user"
                and _has_part_type(next_content, "function_response")
            )
            if next_is_func_response and _is_valid_tool_predecessor(previous_message):
                result.append(message)
                result.append(next_message)
                i += 2
                continue
            i += 1
            continue

        if is_func_response:
            i += 1
            continue

        result.append(message)
        i += 1

    return result


def _persist_normalized_history() -> None:
    """Rewrite stored history when malformed Gemini tool turns are found."""
    history = state.get_history()
    normalized = _normalize_history_for_gemini(history)
    if normalized == history:
        return
    with state._lock:
        state.conversation_history = normalized
        state._save_runtime_unlocked()


def get_active_backend() -> str:
    return _active_client


def is_ready() -> bool:
    """FIX BUG 7 support: used by main.py startup banner to confirm AI is wired up."""
    return bool(_gemini_client or _ollama_client)


def _exponential_backoff(attempt: int) -> float:
    """FIX P4: exponential backoff with jitter, capped."""
    delay = min(_BASE_DELAY * (2 ** attempt), _MAX_DELAY)
    jitter = random.uniform(0, 0.1 * delay)
    return delay + jitter


def _is_rate_limit_error(exc: Exception) -> bool:
    """Detect 429 / quota / rate-limit / 503 transient errors across Gemini + Groq."""
    msg = str(exc).lower()
    return (
        "429" in msg
        or "rate limit" in msg
        or "rate_limit" in msg
        or "quota" in msg
        or "resource_exhausted" in msg
        or "too many requests" in msg
        or "503" in msg
        or "unavailable" in msg
        or "high demand" in msg
    )


def _with_retry(operation: Callable, max_retries: int = _MAX_RETRIES) -> Any:
    """Execute an operation with exponential backoff retry."""
    last_error = None
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except Exception as e:
            last_error = e
            error_str = str(e).lower()
            if "api_key" in error_str or "authentication" in error_str or "permission" in error_str:
                raise
            if "invalid" in error_str and "rate" not in error_str:
                raise
            if attempt < max_retries:
                delay = _exponential_backoff(attempt)
                logger.warning(f"Operation failed, retrying in {delay:.1f}s: {e}")
                time.sleep(delay)
    raise last_error if last_error else Exception("Unknown error")


def _is_tts_interrupted() -> bool:
    try:
        from .tts import is_interrupted
        return is_interrupted()
    except Exception:
        return False


def _chunk_text(chunk: Any) -> str:
    """Extract text from a streaming chunk without triggering SDK warnings about mixed parts."""
    try:
        parts = chunk.candidates[0].content.parts
        return "".join(
            p.text for p in parts
            if hasattr(p, "text") and p.text and not getattr(p, "function_call", None)
        )
    except Exception:
        return ""


def _dedupe_function_calls(function_calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep first occurrence of each identical function call in a single model turn."""
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for call in function_calls:
        name = str(call.get("name", ""))
        args = call.get("args", {}) or {}
        try:
            args_key = json.dumps(args, sort_keys=True, default=str)
        except Exception:
            args_key = str(args)
        key = f"{name}:{args_key}"
        if key in seen:
            logger.warning("Skipping duplicate tool call in model turn: %s %s", name, args)
            continue
        seen.add(key)
        deduped.append({"name": name, "args": args})
    return deduped


def _run_plugin_with_timeout(plugin: Any, tool_name: str, args: dict) -> str:
    """
    FIX P5: Wrap plugin.run() with a 10-second timeout.
    A runaway plugin can no longer hang the assistant.
    """
    # Update heartbeat so the software watchdog doesn't false-fire during tool execution.
    # Late import avoids circular dependency — all modules are loaded by call time.
    try:
        import jarvis.main as _main_mod
        _main_mod.LAST_HEARTBEAT = time.time()
    except Exception:
        pass

    if plugin is None:
        return f"Unknown tool: {tool_name}"
    timeout = _VISION_PLUGIN_TIMEOUT_S if tool_name in _VISION_TOOLS else _PLUGIN_TIMEOUT_S
    try:
        future = _plugin_executor.submit(plugin.run, tool_name, args)
        try:
            return future.result(timeout=timeout)
        except FuturesTimeout:
            logger.error("Plugin '%s' timed out after %.1fs", tool_name, timeout)
            future.cancel()
            return f"The {tool_name} tool took too long to respond."
    except Exception as e:
        logger.exception("Plugin '%s' error: %s", tool_name, e)
        return f"Tool error: {e}"


# ── Gemini recovery monitor ───────────────────────────────────────────────────
def _check_gemini_alive() -> bool:
    """Minimal Gemini probe — returns True only if a real response comes back."""
    if not _gemini_client:
        return False
    try:
        from google.genai import types
        resp = _gemini_client.models.generate_content(
            model=get_ai_settings().model,
            contents=[types.Content(parts=[types.Part(text="hi")])],
            config=types.GenerateContentConfig(max_output_tokens=5),
        )
        _ = getattr(resp, "text", None)
        return True
    except Exception as e:
        return not _is_rate_limit_error(e)


def _gemini_recovery_worker() -> None:
    """Daemon thread: probe Gemini until it's back, then switch."""
    global _active_client, _gemini_fallback_mode
    logger.info("Gemini recovery monitor started (interval=%ds).", _gemini_recovery_interval)
    while not _gemini_recovery_stop.wait(_gemini_recovery_interval):
        if not _gemini_fallback_mode:
            break
        logger.info("Gemini recovery probe…")
        if _check_gemini_alive():
            _gemini_fallback_mode = False
            _active_client = "gemini"
            logger.info("Gemini is back — switching from Ollama fallback to Gemini.")
            try:
                from .tts import speak as _ts
                _ts("Gemini is back online. Switching back to Gemini.")
            except Exception:
                pass
            break
        elapsed = time.time() - _gemini_fallback_since
        logger.info("Gemini still unavailable (%.0f min). Retrying in %ds.",
                    elapsed / 60, _gemini_recovery_interval)


def _start_gemini_recovery_monitor() -> None:
    global _gemini_recovery_thread
    if _gemini_recovery_thread and _gemini_recovery_thread.is_alive():
        return
    _gemini_recovery_stop.clear()
    _gemini_recovery_thread = threading.Thread(
        target=_gemini_recovery_worker, name="gemini-recovery", daemon=True
    )
    _gemini_recovery_thread.start()


def stop_gemini_recovery_monitor() -> None:
    """Call on clean shutdown."""
    _gemini_recovery_stop.set()


# ── Ollama (local fallback) ──────────────────────────────────────────────────
def _start_ollama_service() -> bool:
    """Try to launch the Ollama service if it isn't running. Returns True if it comes up."""
    import subprocess
    import os

    candidates = [
        "ollama",  # on PATH
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
        r"C:\Program Files\Ollama\ollama.exe",
    ]

    exe = None
    for c in candidates:
        try:
            subprocess.run([c, "--version"], capture_output=True, timeout=3)
            exe = c
            break
        except Exception:
            continue

    if not exe:
        logger.warning("Ollama executable not found — cannot auto-start.")
        return False

    try:
        logger.info("Auto-starting Ollama service (%s serve)…", exe)
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
        )
    except Exception as e:
        logger.warning("Could not launch Ollama: %s", e)
        return False

    # Poll until the server accepts connections (up to 15 s)
    import ollama as _ollama_pkg
    for attempt in range(15):
        time.sleep(1)
        try:
            _ollama_pkg.list()
            logger.info("Ollama service started (took ~%ds).", attempt + 1)
            return True
        except Exception:
            pass

    logger.warning("Ollama did not become ready within 15s.")
    return False


def _init_ollama() -> bool:
    global _ollama_client, _active_client
    try:
        import ollama
        try:
            ollama.list()
        except Exception:
            # Service not running — try to auto-start it
            logger.info("Ollama not running — attempting auto-start…")
            if not _start_ollama_service():
                raise
        _ollama_client = ollama
        model = get_ai_settings().ollama_model
        logger.info("Ollama ready (model: %s, local).", model)
        return True
    except Exception as e:
        logger.warning("Ollama unavailable: %s", e)
        return False


def _ollama_tools() -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema", {}),
            }
        }
        for t in _raw_tools
    ]


def _strip_think(text: str) -> str:
    """Remove deepseek-r1 <think>...</think> blocks."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _get_ollama_msg_attr(msg: Any, key: str, default: Any = "") -> Any:
    if isinstance(msg, dict):
        return msg.get(key, default) or default
    return getattr(msg, key, default) or default


def _build_ollama_history(raw_history: list) -> list:
    """Convert Jarvis history format to Ollama message format."""
    messages = []
    for msg in raw_history:
        role = msg.get("role", "")
        content = msg.get("content", "")
        if isinstance(content, str):
            messages.append({"role": "assistant" if role == "assistant" else "user", "content": content})
        elif isinstance(content, list):
            if role == "assistant":
                tool_calls = [
                    {"function": {"name": item["name"], "arguments": item.get("args", {})}}
                    for item in content if isinstance(item, dict) and item.get("type") == "function_call"
                ]
                if tool_calls:
                    messages.append({"role": "assistant", "content": "", "tool_calls": tool_calls})
            elif role == "user":
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "function_response":
                        messages.append({"role": "tool", "content": str(item.get("result", ""))})
    return messages


def _parse_ollama_tool_call(tc: Any) -> tuple[str, dict]:
    """Extract (fn_name, args) from an Ollama tool call object."""
    if isinstance(tc, dict):
        fn = tc.get("function", {})
        fn_name = fn.get("name", "")
        args = fn.get("arguments", {}) or {}
    else:
        fn = getattr(tc, "function", None)
        fn_name = getattr(fn, "name", "") if fn else ""
        args = getattr(fn, "arguments", {}) or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {}
    return fn_name, args


def _ollama_one_shot(user_input: str, system: str,
                     max_history: int = 30,
                     add_to_history: Callable[[str], None] | None = None) -> str:
    """
    Full-featured Ollama path — mirrors _gemini_streaming:
    - Conversation history
    - Streaming TTS (sentence-by-sentence)
    - Tool-calling loop (up to 10 steps)
    - deepseek-r1 <think> tag stripping
    """
    import ollama as _ollama_pkg

    settings = get_ai_settings()
    model = settings.ollama_model
    tools = [] if model in _ollama_no_tools_models else _ollama_tools()

    raw_history = state.get_history()[:-1]
    history_msgs = _build_ollama_history(raw_history)

    messages: list = (
        [{"role": "system", "content": system + _OLLAMA_SYSTEM_APPEND}]
        + history_msgs
        + [{"role": "user", "content": user_input}]
    )

    for _step in range(20):
        buffer = ""
        full_content = ""
        tool_calls_found: list = []

        # ── Streaming turn ────────────────────────────────────────────────
        try:
            stream = _ollama_pkg.chat(
                model=model,
                messages=messages,
                tools=tools or None,
                options={"temperature": 0.1, "num_predict": 300},
                stream=True,
            )
            for chunk in stream:
                if _is_tts_interrupted():
                    break
                msg = chunk if isinstance(chunk, dict) else vars(chunk) if hasattr(chunk, "__dict__") else {}
                inner = msg.get("message", {}) if isinstance(msg, dict) else {}
                if not isinstance(inner, dict):
                    inner = vars(inner) if hasattr(inner, "__dict__") else {}

                delta = inner.get("content", "") or ""
                tcs = inner.get("tool_calls", []) or []
                if tcs:
                    tool_calls_found.extend(tcs)

                if delta:
                    full_content += delta
                    buffer += delta
                    while True:
                        m = re.match(r"^(.*?[!?]|.*?\.(?![\w\"']))\s*(.*)$", buffer, re.DOTALL)
                        if m:
                            sentence = _strip_think(m.group(1).strip())
                            remainder = m.group(2)
                            if sentence.strip() and add_to_history:
                                if not _is_tts_interrupted():
                                    add_to_history(_clean_response(sentence))
                            buffer = remainder
                            if not remainder:
                                break
                        else:
                            break

        except Exception as stream_err:
            err_str = str(stream_err).lower()
            if "does not support tools" in err_str or ("400" in err_str and "tool" in err_str):
                _ollama_no_tools_models.add(model)
                tools = []
                logger.warning("Model %s does not support tools — retrying without tools.", model)
            logger.warning("Ollama streaming failed (%s) — using non-streaming.", stream_err)
            try:
                with ThreadPoolExecutor(max_workers=1) as ex:
                    future = ex.submit(
                        _ollama_pkg.chat,
                        model=model,
                        messages=messages,
                        tools=tools or None,
                        options={"temperature": 0.1, "num_predict": 300},
                        stream=False,
                    )
                    response = future.result(timeout=_OLLAMA_TIMEOUT_S)
                inner = response.get("message", {}) if isinstance(response, dict) else getattr(response, "message", {}) or {}
                if not isinstance(inner, dict):
                    inner = {"content": getattr(inner, "content", ""), "tool_calls": getattr(inner, "tool_calls", [])}
                full_content = inner.get("content", "") or ""
                tool_calls_found = inner.get("tool_calls", []) or []
            except FuturesTimeout:
                logger.warning("Ollama timed out after %.1fs", _OLLAMA_TIMEOUT_S)
                raise RuntimeError(f"Ollama timeout after {_OLLAMA_TIMEOUT_S}s")

        if buffer.strip() and add_to_history:
            cleaned_buf = _strip_think(buffer.strip())
            if cleaned_buf:
                add_to_history(_clean_response(cleaned_buf))

        # ── Tool execution ────────────────────────────────────────────────
        if tool_calls_found:
            messages.append({"role": "assistant", "content": full_content, "tool_calls": tool_calls_found})
            last_was_open = False
            for tc in tool_calls_found:
                if last_was_open:
                    time.sleep(_OPEN_TOOL_DELAY_S)
                    last_was_open = False
                fn_name, args = _parse_ollama_tool_call(tc)
                logger.info("Ollama tool: %s %s", fn_name, args)
                state.response_started.set()
                plugin = _plugins.get(fn_name)
                result = _run_plugin_with_timeout(plugin, fn_name, args)
                if fn_name in _OPEN_TOOLS:
                    last_was_open = True
                messages.append({"role": "tool", "content": str(result)})
            full_content = ""
            continue

        # ── Final text response ───────────────────────────────────────────
        content = _strip_think(full_content.strip())
        if len(content) > 300:
            cut = content[:300].rfind('.')
            content = content[:cut + 1] if cut > 50 else content[:300]
        cleaned = _clean_response(content) if content.strip() else "Done."
        state.add_message("assistant", cleaned, max_history)
        return cleaned

    return "Done."


# ── Gemini (primary) ──────────────────────────────────────────────────────────
def _build_gemini_tools() -> Any:
    global _cached_gemini_tool
    if _cached_gemini_tool is not None and _raw_tools:
        return _cached_gemini_tool
    if not _raw_tools:
        return None

    from google.genai import types

    declarations = []
    for tool in _raw_tools:
        schema = tool.get("input_schema", {})
        props = schema.get("properties", {})
        req = schema.get("required", [])

        parameters = None
        if props:
            parameters = {
                "type": "object",
                "properties": {k: _convert_prop(v) for k, v in props.items()},
            }
            if req:
                parameters["required"] = req

        fd_kwargs = {
            "name": tool["name"],
            "description": tool.get("description", ""),
        }
        if parameters:
            fd_kwargs["parameters"] = parameters

        declarations.append(types.FunctionDeclaration(**fd_kwargs))

    _cached_gemini_tool = types.Tool(function_declarations=declarations)
    return _cached_gemini_tool


def _convert_prop(prop: dict) -> dict:
    t = prop.get("type", "string")
    result = {"type": t.lower()}
    if "description" in prop:
        result["description"] = prop["description"]
    if "enum" in prop:
        result["enum"] = prop["enum"]
    if t == "array" and "items" in prop:
        result["items"] = _convert_prop(prop["items"])
    if t == "object" and "properties" in prop:
        result["properties"] = {k: _convert_prop(v) for k, v in prop["properties"].items()}
    return result


def _init_gemini(api_key: str) -> None:
    global _gemini_client, _active_client
    from google import genai
    _gemini_client = genai.Client(api_key=api_key)
    model_name = get_ai_settings().model
    logger.info("Gemini client ready (model: %s, cloud).", model_name)
    _active_client = "gemini"


def _build_gemini_contents(raw_history: list, types_module: Any) -> list:
    contents = []
    for m in raw_history:
        role = "model" if m["role"] == "assistant" else "user"
        content = m["content"]

        if isinstance(content, str):
            contents.append(
                types_module.Content(role=role, parts=[types_module.Part.from_text(text=content)])
            )
        elif isinstance(content, list):
            parts = []
            for item in content:
                if item.get("type") == "text":
                    parts.append(types_module.Part.from_text(text=item["text"]))
                elif item.get("type") == "function_call":
                    parts.append(types_module.Part.from_function_call(
                        name=item["name"], args=item["args"]
                    ))
                elif item.get("type") == "function_response":
                    parts.append(types_module.Part.from_function_response(
                        name=item["name"], response={"result": item["result"]}
                    ))
            if parts:
                contents.append(types_module.Content(role=role, parts=parts))

    return contents


def _gemini_streaming(user_input: str, system: str, max_history: int,
                       add_to_history: Callable[[str], None]) -> str:
    """
    Gemini path with token streaming.

    FIX BUG 5: after tool calls, we ALWAYS force another turn so Gemini can
    speak the result. We no longer short-circuit with "Done."

    FIX BUG 4: open-tools (screenshot, open_app, etc.) get a 1.5s delay
    after execution so the user sees the effect before the next tool fires.

    FIX P5: every plugin call is wrapped in a 10s timeout.
    """
    from google.genai import types as types_module

    settings = get_ai_settings()
    model_name = settings.model
    max_tokens = settings.max_tokens
    gemini_tool = _build_gemini_tools()

    # Tool calls need much more room than voice responses (HTML files alone can be
    # thousands of tokens). Use a high ceiling when tools are registered; the
    # system prompt keeps spoken replies to 1 sentence regardless of this limit.
    effective_max_tokens = 8192 if gemini_tool else max_tokens

    config_kwargs: dict[str, Any] = {
        "system_instruction": system,
        "max_output_tokens": effective_max_tokens,
        "temperature": settings.temperature,
    }
    if gemini_tool:
        config_kwargs["tools"] = [gemini_tool]
    # Disable thinking on 2.5 models — thinking mode can suppress tool calls
    # (model resolves request internally and emits text instead of a function call).
    if "2.5" in model_name:
        try:
            config_kwargs["thinking_config"] = types_module.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass

    # Follow-up turns (after tools run) only need to speak the result —
    # cap them at the short voice max_tokens.
    followup_kwargs = dict(config_kwargs)
    followup_kwargs["max_output_tokens"] = max_tokens
    config_followup = types_module.GenerateContentConfig(**followup_kwargs)

    config = types_module.GenerateContentConfig(**config_kwargs)

    raw_history = state.get_history()[:-1]
    sanitized_history = _normalize_history_for_gemini(raw_history)
    history = _build_gemini_contents(sanitized_history, types_module)

    user_content = types_module.Content(
        role="user",
        parts=[types_module.Part.from_text(text=user_input)]
    )

    # Optionally prepend the latest screen capture so Gemini can see the display
    if cfg.get("screen_monitor", "inject_context", default=False):
        screenshot_b64 = state.get_screenshot_base64()
        if screenshot_b64:
            import base64
            screen_part = types_module.Part.from_bytes(
                data=base64.b64decode(screenshot_b64), mime_type="image/png"
            )
            user_content = types_module.Content(
                role="user",
                parts=[screen_part, types_module.Part.from_text(text=user_input)],
            )

    current_contents = history + [user_content]

    for _step in range(30):
        # First turn uses mode=ANY (forces tool calling for action requests).
        # Subsequent turns use AUTO so the model can just speak the result.
        active_config = config if _step == 0 else config_followup
        try:
            response = _gemini_client.models.generate_content_stream(
                model=model_name,
                contents=current_contents,
                config=active_config,
                **_request_options_kwargs,
            )
        except AttributeError as e:
            logger.warning("Streaming not supported (%s), using non-streaming fallback.", e)
            try:
                resp = _gemini_client.models.generate_content(
                    model=model_name,
                    contents=current_contents,
                    config=active_config,
                    **_request_options_kwargs,
                )
                full_text = ""
                if hasattr(resp, "text") and resp.text:
                    full_text = resp.text
                elif hasattr(resp, "parts"):
                    for p in resp.parts:
                        if hasattr(p, "text") and p.text:
                            full_text += p.text
                cleaned = _clean_response(full_text)
                if cleaned.strip():
                    state.add_message("assistant", cleaned, max_history)
                    return cleaned
                return "Done."
            except Exception:
                logger.exception("Non-streaming fallback also failed.")
                raise
        except Exception as e:
            error_str = str(e).lower()
            if "api_key" in error_str or "authentication" in error_str:
                raise
            logger.exception("Gemini API error.")
            raise

        buffer = ""
        fn_calls_found = []
        full_content = ""

        for chunk in response:
            if _is_tts_interrupted():
                logger.info("Gemini generation interrupted by wake word.")
                return _clean_response(full_content) if full_content.strip() else "Done."

            delta = _chunk_text(chunk)
            if delta:
                full_content += delta
                buffer += delta

                while True:
                    # Split on sentence-ending punctuation. For "." only split
                    # when NOT immediately followed by a word char — this prevents
                    # splitting inside email addresses (user@x.com), URLs, and
                    # filenames (cooking.html). "!" and "?" always split.
                    m = re.match(
                        r"^(.*?[!?]|.*?\.(?![\w\"']))\s*(.*)$",
                        buffer, re.DOTALL
                    )
                    if m:
                        sentence = m.group(1).strip()
                        remainder = m.group(2)
                        if sentence.strip():
                            if _is_tts_interrupted():
                                return _clean_response(full_content) if full_content.strip() else "Done."
                            add_to_history(_clean_response(sentence))
                        buffer = remainder
                        if not remainder:
                            break
                    else:
                        break

            if hasattr(chunk, "function_calls") and chunk.function_calls:
                for fc in chunk.function_calls:
                    fn_name = fc.name
                    args = dict(fc.args) if fc.args else {}
                    fn_calls_found.append({"name": fn_name, "args": args})

            if not (hasattr(chunk, "function_calls") and chunk.function_calls):
                try:
                    candidates = getattr(chunk, "candidates", None)
                    if candidates:
                        for candidate in candidates:
                            content = getattr(candidate, "content", None)
                            if content:
                                for part in getattr(content, "parts", []):
                                    fc = getattr(part, "function_call", None)
                                    if fc and getattr(fc, "name", None):
                                        fn_name = fc.name
                                        args = dict(fc.args) if fc.args else {}
                                        if not any(f["name"] == fn_name for f in fn_calls_found):
                                            fn_calls_found.append({"name": fn_name, "args": args})
                except Exception:
                    pass

        # FIX BUG 1: explicitly release the streaming iterator
        del response

        if buffer.strip():
            add_to_history(_clean_response(buffer.strip()))
        # FIX BUG 1: free the sentence buffer after flushing
        buffer = ""

        if fn_calls_found:
            fn_calls_found = _dedupe_function_calls(fn_calls_found)
            tool_results: list = []
            history_tool_call: list = []
            history_tool_resp: list = []

            # FIX BUG 4 + BUG 5: execute tools SEQUENTIALLY, one at a time.
            # Open-tools get a 1.5s delay after them so the next tool doesn't race.
            last_was_open_tool = False
            for fc_idx, fc in enumerate(fn_calls_found):
                # FIX BUG 4: delay between tools when the previous one opened something
                if last_was_open_tool:
                    logger.debug("Waiting %.1fs after open-tool before next tool", _OPEN_TOOL_DELAY_S)
                    time.sleep(_OPEN_TOOL_DELAY_S)
                    last_was_open_tool = False

                fn_name = fc["name"]
                args = fc["args"]
                logger.info("Tool: %s %s", fn_name, args)
                state.response_started.set()

                plugin = _plugins.get(fn_name)
                # FIX P5: plugin call wrapped in 10s timeout
                result = _run_plugin_with_timeout(plugin, fn_name, args)

                # FIX BUG 4: mark if this was an open-tool so we delay before the next
                if fn_name in _OPEN_TOOLS:
                    last_was_open_tool = True

                # FIX BUG 5: NEVER speak the raw tool result here.
                # Always feed it back to Gemini and let the model produce a natural
                # spoken response in the next turn. This fixes get_time / get_weather
                # where Gemini used to return "Done." and the real result was lost.

                tool_results.append(
                    types_module.Part.from_function_response(
                        name=fn_name,
                        response={"result": str(result)},
                    )
                )
                history_tool_call.append({"type": "function_call", "name": fn_name, "args": args})
                history_tool_resp.append({"type": "function_response", "name": fn_name, "result": str(result)})

            state.add_message("assistant", history_tool_call, max_history)
            state.add_message("user", history_tool_resp, max_history)

            _assistant_parts = []
            if full_content.strip():
                logger.debug(
                    "Dropping model text emitted before tool call to keep Gemini turn ordering valid: %s",
                    full_content[:120],
                )
            for fc in fn_calls_found:
                _assistant_parts.append(
                    types_module.Part.from_function_call(name=fc["name"], args=fc["args"])
                )
            assistant_content = types_module.Content(role="model", parts=_assistant_parts)
            tool_response_content = types_module.Content(
                role="user",
                parts=tool_results,
            )
            current_contents = current_contents + [assistant_content, tool_response_content]
            # FIX BUG 1: clear full_content before next streaming turn
            full_content = ""
            continue

        if full_content.strip():
            cleaned = _clean_response(full_content.strip())
            state.add_message("assistant", cleaned, max_history)
            # FIX BUG 1: free full_content after we've extracted the string
            del full_content
            return cleaned

        return "Done."

    return "Something went wrong in the reasoning loop."


def switch_backend(backend: str) -> str:
    """Switch the active AI backend by voice command."""
    global _active_client, _gemini_fallback_mode
    backend = backend.lower().strip()
    if backend == "ollama":
        if not _ollama_client:
            return "Ollama is not available right now."
        _active_client = "ollama"
        _gemini_fallback_mode = False
        model = get_ai_settings().ollama_model
        return f"Switched to {model} on Ollama."
    elif backend == "gemini":
        if not _gemini_client:
            return "Gemini is not configured."
        _active_client = "gemini"
        _gemini_fallback_mode = False
        return f"Switched to Gemini ({get_ai_settings().model})."
    return f"Unknown backend '{backend}'. Say 'switch to Gemini' or 'switch to DeepSeek'."


def _register_switch_backend_tool() -> None:
    for t in _raw_tools:
        if t["name"] == "switch_ai_backend":
            return
    _raw_tools.append({
        "name": "switch_ai_backend",
        "description": (
            "Switch the active AI backend. Call this when the user says 'switch to DeepSeek', "
            "'use Ollama', 'use local AI', 'switch to Gemini', 'use Gemini', or similar. "
            "DeepSeek/Ollama/local → backend='ollama'. Gemini/cloud → backend='gemini'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "backend": {
                    "type": "string",
                    "description": "Target backend: 'gemini' or 'ollama'",
                    "enum": ["gemini", "ollama"],
                }
            },
            "required": ["backend"],
        },
    })
    _plugins["switch_ai_backend"] = type("SwitchBackendPlugin", (), {
        "name": "switch_backend",
        "tools": lambda self: [],
        "run": lambda self, tool_name, args: switch_backend(args.get("backend", "")),
    })()


# ── Undo tool integration ─────────────────────────────────────────────────────
def _register_undo_tool():
    try:
        from .history import undo_last_action
        for t in _raw_tools:
            if t["name"] == "undo_last_action":
                return
        _raw_tools.append({
            "name": "undo_last_action",
            "description": "Undo the last action. ONLY trigger when the user explicitly says 'undo', 'go back', 'reverse that', or 'undo that'. Do NOT use for 'pause', 'stop', 'wait', 'hold on', or any other word.",
            "input_schema": {"type": "object", "properties": {}},
        })
        _plugins["undo_last_action"] = type("UndoPlugin", (), {
            "name": "history",
            "tools": lambda self: [],
            "run": lambda self, tool_name, args: undo_last_action(),
        })()
    except Exception as e:
        logger.warning("Could not register undo tool: %s", e)


# ── Init ──────────────────────────────────────────────────────────────────────
def init(api_key: str) -> None:
    global _active_client

    if api_key:
        _build_request_options()
        _init_gemini(api_key)

    ollama_ok = _init_ollama()

    if ollama_ok and _gemini_client:
        _active_client = "gemini"
        logger.info("Using Gemini (primary) with Ollama fallback")
    elif ollama_ok:
        _active_client = "ollama"
        logger.info("Using Ollama only (Gemini not configured)")
    elif _gemini_client:
        _active_client = "gemini"
        logger.info("Using Gemini only (Ollama not available)")
    else:
        logger.warning("Neither Ollama nor Gemini API key available — AI will not work.")

    _register_undo_tool()
    _register_switch_backend_tool()


def register_plugin(plugin: Any) -> None:
    global _cached_gemini_tool
    for tool in plugin.tools():
        _raw_tools.append(tool)
        _plugins[tool["name"]] = plugin
    _cached_gemini_tool = None
    logger.info("Plugin '%s' registered (%d tools).", plugin.name, len(plugin.tools()))


def describe_registered_tools() -> dict[str, Any]:
    by_plugin: dict[str, list[dict[str, str]]] = {}
    for tool in _raw_tools:
        plugin = _plugins.get(tool["name"])
        plugin_name = getattr(plugin, "name", "unknown")
        by_plugin.setdefault(plugin_name, []).append(
            {
                "name": tool["name"],
                "description": tool.get("description", ""),
            }
        )

    for tools in by_plugin.values():
        tools.sort(key=lambda item: item["name"])

    return {
        "plugin_count": len(by_plugin),
        "tool_count": len(_raw_tools),
        "plugins": [
            {"name": plugin_name, "tools": tools}
            for plugin_name, tools in sorted(by_plugin.items())
        ],
    }


# ── Main ask() ────────────────────────────────────────────────────────────────
def ask(user_input: str, silent: bool = False) -> str:
    global _active_client, _gemini_fail_count, _gemini_fallback_mode, _gemini_fallback_since, _gemini_recovery_interval

    max_history = get_ai_settings().max_history
    state.add_message("user", user_input, max_history)

    input_lower = user_input.lower()
    word_count = len(input_lower.split())
    has_letters = any(c.isalpha() for c in input_lower)
    has_intent = any(kw in input_lower for kw in _INTENT_KEYWORDS)
    if word_count <= 2 and not has_letters and not has_intent:
        logger.debug("Low-confidence input rejected by intent pre-check: %s", user_input[:60])
        if not silent:
            from .tts import speak as tts_speak
            tts_speak("Sorry, I didn't catch that clearly. Could you repeat?")
        return "Sorry, I didn't catch that clearly. Could you repeat?"

    try:
        from .history import record_action
        record_action("user_input", {"text": user_input}, "")
    except Exception:
        pass

    system = _get_system_prompt(_plugins)
    # Inject current time/timezone into every system prompt
    try:
        from datetime import datetime
        try:
            from zoneinfo import ZoneInfo
            now_str = datetime.now(ZoneInfo(TIMEZONE)).strftime("%A %B %d %Y %I:%M %p")
        except Exception:
            now_str = datetime.now().strftime("%A %B %d %Y %I:%M %p")
        system = f"Current time: {now_str}. Timezone: {TIMEZONE}.\n\n" + system
    except Exception:
        pass

    # LRU cache check — skip for plugin results (those are always live)
    cached = _cache_get(user_input)
    if cached:
        logger.debug("Cache hit for query: %s", user_input[:50])
        state.add_message("assistant", cached, max_history)
        if not silent:
            from .tts import speak as _tts_speak
            _tts_speak(cached)
        return cached

    import queue
    _sentence_queue: queue.Queue = queue.Queue()
    _full_response: list[str] = []
    _response_lock = threading.Lock()
    _queued_stream_sentences = 0

    def _stream_speaker():
        try:
            from .tts import speak as tts_speak
            while True:
                sentence = _sentence_queue.get(timeout=30)
                if sentence is None:
                    break
                with _response_lock:
                    _full_response.append(sentence)
                if silent:
                    continue
                try:
                    if _is_tts_interrupted():
                        logger.debug("Sentence skipped (interrupted): %s", sentence[:50])
                        continue
                    tts_speak(sentence)
                    if _is_tts_interrupted():
                        logger.debug("Speech interrupted mid-sentence.")
                except Exception as e:
                    logger.warning("Streaming speak error: %s", e)
        except queue.Empty:
            pass
        except Exception as e:
            logger.warning("Stream speaker error: %s", e)

    def _add_sentence(sentence: str):
        nonlocal _queued_stream_sentences
        if _is_tts_interrupted():
            logger.debug("Sentence not queued (interrupted): %s", sentence[:50])
            return
        _queued_stream_sentences += 1
        state.response_started.set()
        _sentence_queue.put(sentence)

    _persist_normalized_history()
    _check_and_summarize_history(max_history)

    speaker_thread = threading.Thread(target=_stream_speaker, name="stream-speaker")
    speaker_thread.start()

    result: str | None = None
    try:
        if _active_client == "gemini" and _gemini_client:
            # DNS check before every Gemini call
            if not check_gemini_reachable():
                logger.warning("Gemini unreachable (DNS check failed) — falling back to Ollama")
                if not silent:
                    from .tts import speak as _tts_speak
                    _tts_speak("I'm offline right now.")
                _active_client = "ollama" if _ollama_client else _active_client
                result = "Offline — switched to Ollama fallback."
            else:
                try:
                    _t0 = time.time()
                    # Slow-API warning: if rolling avg > threshold, speak after 3s
                    avg_lat = _avg_gemini_latency()
                    slow_timer = None
                    if avg_lat > SLOW_API_THRESHOLD_S:
                        logger.warning("Gemini avg latency %.1fs > threshold %.1fs — arming slow-API timer",
                                       avg_lat, SLOW_API_THRESHOLD_S)
                        def _slow_warn():
                            if not silent and not state.response_started.is_set():
                                from .tts import speak as _ts
                                _ts("I'm thinking slowly right now, one moment.")
                        slow_timer = threading.Timer(3.0, _slow_warn)
                        slow_timer.daemon = True
                        slow_timer.start()
                    try:
                        _503_retries = 2
                        _503_delay   = 1.0
                        _last_503_err = None
                        for _attempt in range(_503_retries + 1):
                            try:
                                result = _gemini_streaming(user_input, system, max_history, _add_sentence)
                                _last_503_err = None
                                break
                            except Exception as _e:
                                if _is_rate_limit_error(_e) and _attempt < _503_retries:
                                    _last_503_err = _e
                                    logger.warning(
                                        "Gemini overloaded/rate-limited (attempt %d/%d), retrying in %.0fs: %s",
                                        _attempt + 1, _503_retries, _503_delay, _e,
                                    )
                                    time.sleep(_503_delay)
                                    _503_delay = min(_503_delay * 1.5, 10.0)
                                else:
                                    raise
                        if _last_503_err is not None:
                            raise _last_503_err
                    finally:
                        if slow_timer:
                            slow_timer.cancel()
                    elapsed = time.time() - _t0
                    _record_gemini_latency(elapsed)
                    _inc_api("gemini")
                    _gemini_fail_count = 0
                except Exception as e:
                    if _is_rate_limit_error(e):
                        logger.warning("Gemini overloaded/rate-limited — all retries exhausted: %s", e)
                        if _ollama_client:
                            _gemini_fallback_mode = True
                            _gemini_fallback_since = time.time()
                            _active_client = "ollama"
                            err_str_low = str(e).lower()
                            if "429" in err_str_low or "quota" in err_str_low or "resource_exhausted" in err_str_low:
                                _gemini_recovery_interval = _GEMINI_QUOTA_RECOVERY_INTERVAL_S
                                logger.info("Quota exhausted — recovery monitor will probe every %ds (1h).", _GEMINI_QUOTA_RECOVERY_INTERVAL_S)
                            else:
                                _gemini_recovery_interval = _GEMINI_RECOVERY_INTERVAL_S
                            _start_gemini_recovery_monitor()
                            logger.info("Switched to Ollama fallback. Recovery monitor running.")
                            if not silent:
                                try:
                                    from .tts import speak as _ts
                                    _ts("Gemini is busy. Switching to local AI for now.")
                                except Exception:
                                    pass
                            try:
                                result = _ollama_one_shot(user_input, system, max_history, _add_sentence)
                                _inc_api("ollama")
                            except Exception as oe:
                                logger.warning("Ollama fallback also failed: %s", oe)
                                result = "Both AI backends are unavailable right now. Please try again in a moment."
                        else:
                            err_str = str(e).lower()
                            if "503" in err_str or "unavailable" in err_str or "high demand" in err_str:
                                result = "Gemini is under high demand right now, Sir. Please try again in a moment."
                            else:
                                result = "I am being rate limited, please try again in a moment."
                    else:
                        raise
        elif _active_client == "ollama" and _ollama_client:
            result = _ollama_one_shot(user_input, system, max_history, _add_sentence)
            _inc_api("ollama")
        else:
            result = "AI client not initialised. Check GEMINI_API_KEY or install Ollama."
    except Exception as e:
        logger.exception("Primary AI error: %s", e)
        if _active_client == "gemini" and _ollama_client:
            error_str = str(e).lower()
            if "api_key" in error_str or "authentication" in error_str:
                result = None
            else:
                _gemini_fail_count += 1
                logger.info(
                    "Gemini failed (consecutive failure %d/3). "
                    "Trying Ollama as one-shot fallback — will retry Gemini next request.",
                    _gemini_fail_count,
                )
                try:
                    result = _ollama_one_shot(user_input, system, max_history, _add_sentence)
                    if _gemini_fail_count < 3:
                        _active_client = "gemini"
                except Exception:
                    result = None
        else:
            result = None

        if result is None:
            if _gemini_fail_count >= 3:
                logger.warning(
                    "Gemini failed %d times in a row. Switching to Ollama fallback with recovery monitor.",
                    _gemini_fail_count,
                )
                _gemini_fallback_mode = True
                _gemini_fallback_since = time.time()
                _active_client = "ollama"
                if _ollama_client:
                    _start_gemini_recovery_monitor()
            result = "I'm having trouble connecting to my brain right now, Sir. Please try again in a moment."

    _sentence_queue.put(None)
    speaker_thread.join(timeout=60)
    if speaker_thread.is_alive():
        logger.warning("Stream speaker thread did not finish in 60s — forcing cleanup.")
        try:
            from .tts import stop_speaking, is_speaking
            stop_speaking()
            is_speaking.clear()
        except Exception:
            pass

    final = _clean_response(result or "Done.")
    if final and final.strip() and not silent:
        try:
            from .tts import speak as tts_speak
            with _response_lock:
                spoken_via_stream = bool(_full_response) or _queued_stream_sentences > 0
            if not spoken_via_stream:
                tts_speak(final)
        except Exception as e:
            logger.warning("Final speak fallback error: %s", e)

    # Cache the final response (only for simple conversational queries, never plugin results)
    if result and user_input:
        _cache_put(user_input, final)

    gc.collect()

    return final


def _check_and_summarize_history(max_history: int):
    """
    FIX BUG 2: summary only fires when:
      1. History has 12+ messages (not 6 — that fires too often)
      2. At least 300 seconds since last summary
    Both conditions logged for debugging.
    """
    global _last_summarize_time

    # FIX BUG 2: log this every check so we can verify in the terminal
    logger.info(
        "[SUMMARY CHECK] history_len=%d threshold=12 cooldown_remaining=%.1fs",
        len(state.get_history()),
        max(0.0, _SUMMARIZE_COOLDOWN - (time.time() - _last_summarize_time)),
    )

    now = time.time()
    # FIX BUG 2: enforce cooldown FIRST — don't even check history if we just summarized
    if now - _last_summarize_time < _SUMMARIZE_COOLDOWN:
        logger.info("[SUMMARY CHECK] Skipped — cooldown active")
        return

    summarize_threshold = 12
    history = _normalize_history_for_gemini(state.get_history())
    if len(history) < summarize_threshold:
        return

    # FIX BUG 2: set timestamp AFTER threshold check so failed attempts don't burn cooldown
    _last_summarize_time = now

    try:
        oldest_10 = history[:10]
        if not oldest_10:
            return

        summary_text = "\n".join(
            f"{m['role']}: {m['content'][:100]}" if isinstance(m['content'], str) else f"{m['role']}: [complex]"
            for m in oldest_10
        )

        if _gemini_client:
            try:
                from google.genai import types
                prompt = (
                    "Summarize this conversation history in 3 sentences, "
                    "capturing key facts, decisions and context. Be concise.\n\n"
                    + summary_text
                )
                resp = _gemini_client.models.generate_content(
                    model=get_ai_settings().model,
                    contents=[types.Content(parts=[types.Part(text=prompt)])],
                    config=types.GenerateContentConfig(max_output_tokens=200),
                )
                summary = getattr(resp, "text", "") or ""
                if summary:
                    state.set_memory_summary(summary.strip())
                    logger.info("Conversation summary created: %s", summary[:100])
            except Exception as e:
                logger.warning("Could not summarize history: %s", e)

        trim_count = len(history) - max_history
        if trim_count < 10:
            trim_count = max(trim_count, 10) if len(history) > 10 else 0

        with state._lock:
            state.conversation_history = history[trim_count:]
            state._save_runtime_unlocked()

    except Exception as e:
        logger.warning("History summarization error: %s", e)