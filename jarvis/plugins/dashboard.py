"""
jarvis/plugins/dashboard.py - Web dashboard at http://localhost:8000

Features:
  - Mic button — click to listen, Jarvis processes voice command
  - All commands spoken aloud via TTS (same as voice commands)
  - Live stats: CPU, RAM, battery, disk — refresh every 5s
  - Live conversation history synced with voice commands
  - Now playing + timers
  - All quick action buttons wired and working
  - Plugin status panel
  - Full chat input with Enter key support

Enable in config.yaml:
  server:
    enabled: true
    port: 8000
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
from typing import Any

from ..core.activity import get_activity
from ..core.approvals import approve_request, list_approvals, reject_request
from ..core.config import cfg, DASHBOARD_TOKEN
from ..core.plugin import Plugin
from ..core.permissions import get_policy_snapshot, update_policies
from ..core.session import voice_session
from ..core.state  import state

logger = logging.getLogger("jarvis.dashboard")

_server_thread: threading.Thread | None = None
_ask_fn   = None
_speak_fn = None
_listen_fn = None
_server_port: int | None = None
_dashboard_start_time: float = time.time()
_ws_clients: set = set()
_ws_clients_lock = threading.Lock()


def _resolve_memory_plugin():
    """Prefer the live memory plugin so the dashboard sees current in-memory state."""
    try:
        from ..core import ai as _ai

        seen: set[int] = set()
        for plugin in _ai._plugins.values():
            plugin_id = id(plugin)
            if plugin_id in seen:
                continue
            seen.add(plugin_id)
            if getattr(plugin, "name", "") == "memory":
                return plugin, False
    except Exception:
        pass

    from ..plugins.memory import MemoryPlugin

    plugin = MemoryPlugin()
    return plugin, True


def _use_memory_plugin(callback):
    plugin, should_close = _resolve_memory_plugin()
    try:
        return callback(plugin)
    finally:
        if should_close and hasattr(plugin, "_conn") and plugin._conn is not None:
            plugin._conn.close()


def _build_memory_snapshot(query: str = "") -> dict[str, Any]:
    """Return structured memory data for the dashboard."""
    try:
        return _use_memory_plugin(
            lambda plugin: plugin.search_snapshot(query) if query else plugin.export_snapshot()
        )
    except Exception as e:
        logger.error("Memory snapshot error: %s", e)
        return {
            "current_user": "default",
            "facts": [],
            "preferences": {},
            "contacts": [],
            "error": str(e),
        }


def _build_conversation_export(query: str = "") -> dict[str, Any]:
    """Return structured conversation export, optionally filtered."""
    history = state.get_history()
    if query:
        q = query.lower().strip()
        history = [
            item for item in history
            if q in str(item.get("role", "")).lower() or q in str(item.get("content", "")).lower()
        ]
    return {
        "count": len(history),
        "summary": getattr(state, "memory_summary", ""),
        "history": history,
    }


def _build_diagnostics_snapshot() -> dict[str, Any]:
    """Return dashboard diagnostics and setup state."""
    import os
    session = voice_session.snapshot()

    diagnostics = {
        "config_warnings": cfg.validate(),
        "env": {
            "gemini": bool(cfg.get_env("GEMINI_API_KEY")),
            "groq": bool(cfg.get_env("GROQ_API_KEY")),
            "weather": bool(cfg.get_env("OPENWEATHER_API_KEY")),
            "news": bool(cfg.get_env("NEWS_API_KEY")),
            "picovoice": bool(cfg.get_env("PICOVOICE_ACCESS_KEY")),
        },
        "server": {
            "enabled": cfg.get("server", "enabled", default=False),
            "configured_port": cfg.get("server", "port", default=8000),
            "active_port": _server_port,
        },
        "voice_session": {
            "phase": session.phase.value,
            "empty_count": session.empty_count,
            "wake_interrupted": session.wake_interrupted,
        },
        "caps": dict(getattr(state, "caps", {})),
        "integrations": {
            "hue": bool(os.getenv("HUE_BRIDGE_IP")),
            "home_assistant": bool(os.getenv("HA_BASE_URL")),
        },
    }
    return diagnostics


def _build_capabilities_snapshot() -> dict[str, Any]:
    """Return the currently registered Jarvis capability surface."""
    try:
        from ..core import ai

        return ai.describe_registered_tools()
    except Exception as e:
        logger.error("Capabilities snapshot error: %s", e)
        return {
            "plugin_count": 0,
            "tool_count": 0,
            "plugins": [],
            "error": str(e),
        }


_EDITABLE_SETTINGS: dict[tuple[str, str], type] = {
    ("ai", "model"): str,
    ("ai", "max_history"): int,
    ("user", "name"): str,
    ("user", "default_city"): str,
    ("stt", "engine"): str,
    ("stt", "listen_timeout"): int,
    ("stt", "phrase_time_limit"): int,
    ("wake_word", "enabled"): bool,
    ("wake_word", "keyword"): str,
    ("wake_word", "followup_retries"): int,
    ("tts", "engine"): str,
    ("server", "enabled"): bool,
    ("server", "host"): str,
    ("server", "port"): int,
    ("notifications", "ntfy_topic"): str,
    ("autoreply", "enabled"): bool,
    ("security", "rate_limit_enabled"): bool,
    ("security", "max_requests_per_minute"): int,
    ("metrics", "enabled"): bool,
    ("metrics", "export_interval"): int,
    ("health_monitor", "enabled"): bool,
    ("health_monitor", "cpu_threshold"): int,
    ("health_monitor", "memory_threshold_mb"): int,
    ("health_monitor", "disk_threshold_gb"): int,
    ("health_monitor", "battery_threshold"): int,
    ("backup", "enabled"): bool,
    ("backup", "interval_hours"): int,
    ("backup", "keep_count"): int,
    ("retention", "conversation_history_days"): int,
    ("retention", "logs_days"): int,
}


def _build_settings_snapshot() -> dict[str, Any]:
    """Return a safe editable subset of config."""
    return {
        "ai": {
            "model": cfg.get("ai", "model", default="gemini-2.5-flash"),
            "max_history": cfg.get("ai", "max_history", default=30),
        },
        "user": {
            "name": cfg.get("user", "name", default="Sir"),
            "default_city": cfg.get("user", "default_city", default="Delhi"),
        },
        "stt": {
            "engine": cfg.get("stt", "engine", default="whisper"),
            "listen_timeout": cfg.get("stt", "listen_timeout", default=4),
            "phrase_time_limit": cfg.get("stt", "phrase_time_limit", default=8),
        },
        "wake_word": {
            "enabled": cfg.get("wake_word", "enabled", default=True),
            "keyword": cfg.get("wake_word", "keyword", default="jarvis"),
            "followup_retries": cfg.get("wake_word", "followup_retries", default=3),
        },
        "tts": {
            "engine": cfg.get("tts", "engine", default="kokoro"),
        },
        "server": {
            "enabled": cfg.get("server", "enabled", default=False),
            "host": cfg.get("server", "host", default="0.0.0.0"),
            "port": cfg.get("server", "port", default=8000),
        },
        "notifications": {
            "ntfy_topic": cfg.get("notifications", "ntfy_topic", default=""),
        },
        "autoreply": {
            "enabled": cfg.get("autoreply", "enabled", default=True),
        },
        "security": {
            "rate_limit_enabled": cfg.get("security", "rate_limit_enabled", default=True),
            "max_requests_per_minute": cfg.get("security", "max_requests_per_minute", default=100),
        },
        "metrics": {
            "enabled": cfg.get("metrics", "enabled", default=True),
            "export_interval": cfg.get("metrics", "export_interval", default=60),
        },
        "health_monitor": {
            "enabled": cfg.get("health_monitor", "enabled", default=True),
            "cpu_threshold": cfg.get("health_monitor", "cpu_threshold", default=90),
            "memory_threshold_mb": cfg.get("health_monitor", "memory_threshold_mb", default=1024),
            "disk_threshold_gb": cfg.get("health_monitor", "disk_threshold_gb", default=5),
            "battery_threshold": cfg.get("health_monitor", "battery_threshold", default=15),
        },
        "backup": {
            "enabled": cfg.get("backup", "enabled", default=True),
            "interval_hours": cfg.get("backup", "interval_hours", default=24),
            "keep_count": cfg.get("backup", "keep_count", default=7),
        },
        "retention": {
            "conversation_history_days": cfg.get("retention", "conversation_history_days", default=30),
            "logs_days": cfg.get("retention", "logs_days", default=14),
        },
    }


def _update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    """Update editable settings and persist them."""
    for (section, key), expected_type in _EDITABLE_SETTINGS.items():
        if section not in payload or key not in payload[section]:
            continue
        value = payload[section][key]
        if expected_type is bool:
            cfg.set(section, key, value=bool(value))
            continue
        if expected_type is str:
            cfg.set(section, key, value=str(value).strip())
            continue
        if expected_type is int:
            cfg.set(section, key, value=max(0, int(value)))
            continue
    cfg.save()
    return _build_settings_snapshot()


def _build_approvals_snapshot() -> dict[str, Any]:
    items = list_approvals()
    return {
        "count": len(items),
        "items": items,
    }


def _build_activity_snapshot(limit: int = 20) -> dict[str, Any]:
    items = get_activity(limit=limit)
    return {
        "count": len(items),
        "items": items,
    }


def _update_memory_fact(key: str, value: str) -> str:
    return _use_memory_plugin(lambda plugin: plugin.update_fact(key, value))


def _delete_memory_fact(key: str) -> str:
    return _use_memory_plugin(lambda plugin: plugin.delete_fact(key))


def _update_memory_preference(category: str, key: str, value: str) -> str:
    return _use_memory_plugin(lambda plugin: plugin.update_preference(category, key, value))


def _delete_memory_preference(category: str, key: str) -> str:
    return _use_memory_plugin(lambda plugin: plugin.delete_preference(category, key))


def _update_memory_contact(name: str, phone: str, label: str = "") -> str:
    return _use_memory_plugin(lambda plugin: plugin.update_contact(name, phone, label))


def _delete_memory_contact(name: str) -> str:
    return _use_memory_plugin(lambda plugin: plugin._delete_contact(name))


def _run_server(host: str, port: int):
    try:
        import time
        from fastapi import FastAPI, Request
        from fastapi.responses import HTMLResponse, JSONResponse
        from fastapi.middleware.cors import CORSMiddleware
        import uvicorn

        app = FastAPI(title="Jarvis Dashboard")
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )

        from fastapi import Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect

        def _require_auth(
            x_token: str = Header(default=""),
            token: str = Query(default=""),
        ):
            effective = x_token or token
            if DASHBOARD_TOKEN != "change_me" and effective != DASHBOARD_TOKEN:
                raise HTTPException(status_code=403, detail="Invalid token")

        # ── /api/metrics ─────────────────────────────────────────────────────────
        @app.get("/api/metrics")
        def get_metrics():
            """Prometheus metrics endpoint."""
            try:
                from ..core.metrics import format_prometheus
                from fastapi.responses import PlainTextResponse
                return PlainTextResponse(format_prometheus(), media_type="text/plain")
            except Exception as e:
                logger.error("Metrics error: %s", e)
                from fastapi.responses import PlainTextResponse
                return PlainTextResponse("# Error collecting metrics", status_code=500)

        # ── /health + /api/health ────────────────────────────────────────────
        def _build_health_payload() -> dict:
            import subprocess
            import psutil
            from pathlib import Path

            cpu_temp = None
            try:
                raw = Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()
                cpu_temp = round(int(raw) / 1000.0, 1)
            except Exception:
                pass

            ram_pct = None
            disk_free_mb = None
            try:
                ram_pct = round(psutil.virtual_memory().percent, 1)
                disk_free_mb = round(psutil.disk_usage("/").free / 1024 / 1024)
            except Exception:
                pass

            throttled = None
            try:
                r = subprocess.run(
                    ["vcgencmd", "get_throttled"],
                    capture_output=True, text=True, timeout=2,
                )
                if "=" in r.stdout:
                    throttled = r.stdout.strip().split("=")[1]
            except Exception:
                pass

            ollama_online = False
            try:
                import concurrent.futures
                import ollama as _ollama
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                    ex.submit(_ollama.list).result(timeout=2)
                    ollama_online = True
            except Exception:
                pass

            api_counts: dict = {}
            try:
                from ..core.ai import API_COUNTS
                api_counts = dict(API_COUNTS)
            except Exception:
                pass

            return {
                "status": "healthy",
                "uptime_s": round(time.time() - _dashboard_start_time),
                "state": getattr(state, "current_mode", "idle"),
                "cpu_temp": cpu_temp,
                "ram_pct": ram_pct,
                "disk_free_mb": disk_free_mb,
                "last_wake": getattr(state, "last_wake_time", None),
                "ollama_online": ollama_online,
                "throttled": throttled,
                "api_counts": api_counts,
            }

        @app.get("/health", dependencies=[Depends(_require_auth)])
        def health_full():
            """Spec-required /health endpoint with comprehensive system state."""
            try:
                return JSONResponse(_build_health_payload())
            except Exception as e:
                return JSONResponse({"status": "unhealthy", "error": str(e)}, status_code=503)

        @app.get("/api/health", dependencies=[Depends(_require_auth)])
        def health_check():
            """Health check endpoint for dashboard polling."""
            try:
                return JSONResponse(_build_health_payload())
            except Exception as e:
                return JSONResponse({"status": "unhealthy", "error": str(e)}, status_code=503)

        # ── WhatsApp inbound webhook ──────────────────────────────────────────
        @app.post("/api/whatsapp/incoming")
        async def whatsapp_incoming(request: Request):
            """Twilio posts inbound WhatsApp messages here."""
            try:
                form = await request.form()
                form_data = {k: str(v) for k, v in form.items()}
                from ..plugins.autoreply import _handle_incoming
                result = _handle_incoming(form_data)
                from fastapi.responses import Response
                return Response(content=result.get("body", ""), status_code=result.get("status_code", 200))
            except Exception as e:
                logger.error("WhatsApp webhook error: %s", e)
                return Response(content="", status_code=500)

        # ── /api/status ───────────────────────────────────────────────────────
        @app.get("/api/status")
        def get_status():
            try:
                import psutil
                cpu  = psutil.cpu_percent(interval=None)
                ram  = psutil.virtual_memory()
                bat  = psutil.sensors_battery()
                disk = psutil.disk_usage("/")
                system = {
                    "cpu":       round(cpu),
                    "ram":       round(ram.percent),
                    "ram_used":  f"{ram.used / 1024**3:.1f}",
                    "ram_total": f"{ram.total / 1024**3:.1f}",
                    "disk":      round(disk.percent),
                    "disk_free": f"{disk.free / 1024**3:.0f}",
                    "battery":   round(bat.percent) if bat else None,
                    "plugged":   bat.power_plugged if bat else None,
                }
            except Exception:
                system = {
                    "cpu": 0, "ram": 0, "ram_used": "?", "ram_total": "?",
                    "disk": 0, "disk_free": "?", "battery": None, "plugged": None,
                }

            import os
            return JSONResponse({
                "song":    state.get_song() or None,
                "timers":  state.list_timers(),
                "history": state.get_history()[-30:],
                "system":  system,
                "hue_ok":  bool(os.getenv("HUE_BRIDGE_IP")),
                "ha_ok":   bool(os.getenv("HA_BASE_URL")),
            })

        # ── /api/command — runs command AND speaks the response ───────────────
        @app.post("/api/command", dependencies=[Depends(_require_auth)])
        async def run_command(body: dict):
            text = body.get("text", "").strip()
            if not text:
                return JSONResponse({"response": "Empty command."})
            if not _ask_fn:
                return JSONResponse({"response": "AI not initialised."})
            try:
                response = _ask_fn(text)
                return JSONResponse({"response": response or "Done."})
            except Exception as e:
                logger.error("Dashboard command error: %s", e)
                return JSONResponse({"response": f"Error: {e}"})

        # ── /api/listen — activates mic and listens for one command ──────────
        @app.post("/api/listen", dependencies=[Depends(_require_auth)])
        async def listen_once():
            """
            Called when the mic button is pressed.
            Runs listen() in a thread, processes the result with ask(),
            speaks the response, and returns both transcript + response.
            """
            if not _listen_fn or not _ask_fn:
                return JSONResponse({
                    "transcript": "",
                    "response":   "Jarvis not fully initialised.",
                })
            try:
                import asyncio
                # Run listen() in executor — it blocks for 2-4s and must not stall uvicorn's event loop
                transcript = await asyncio.get_event_loop().run_in_executor(None, _listen_fn)
                if not transcript:
                    return JSONResponse({
                        "transcript": "",
                        "response":   "I didn't catch anything. Try again.",
                    })
                response = _ask_fn(transcript)
                return JSONResponse({
                    "transcript": transcript,
                    "response":   response or "Done.",
                })
            except Exception as e:
                logger.error("Dashboard listen error: %s", e)
                return JSONResponse({
                    "transcript": "",
                    "response":   f"Listen error: {e}",
                })

        # ── /api/history ──────────────────────────────────────────────────────
        @app.get("/api/history")
        def get_history():
            return JSONResponse(state.get_history())

        @app.get("/api/memory", dependencies=[Depends(_require_auth)])
        def get_memory():
            return JSONResponse(_build_memory_snapshot())

        @app.get("/api/memory/search", dependencies=[Depends(_require_auth)])
        def search_memory(q: str = ""):
            return JSONResponse(_build_memory_snapshot(q))

        @app.get("/api/export/conversation")
        def export_conversation(q: str = ""):
            return JSONResponse(_build_conversation_export(q))

        @app.get("/api/diagnostics")
        def get_diagnostics():
            return JSONResponse(_build_diagnostics_snapshot())

        @app.get("/api/capabilities")
        def get_capabilities():
            return JSONResponse(_build_capabilities_snapshot())

        @app.get("/api/settings", dependencies=[Depends(_require_auth)])
        def get_settings():
            return JSONResponse(_build_settings_snapshot())

        @app.post("/api/settings", dependencies=[Depends(_require_auth)])
        async def update_settings(request: Request):
            try:
                body = await request.json()
                return JSONResponse(_update_settings(body))
            except Exception as e:
                logger.error("Settings update error: %s", e)
                return JSONResponse({"error": str(e)}, status_code=400)

        @app.get("/api/permissions")
        def get_permissions():
            return JSONResponse(get_policy_snapshot())

        @app.post("/api/permissions")
        async def save_permissions(request: Request):
            try:
                body = await request.json()
                return JSONResponse(update_policies(body.get("updates", {})))
            except Exception as e:
                logger.error("Permissions update error: %s", e)
                return JSONResponse({"error": str(e)}, status_code=400)

        @app.get("/api/approvals")
        def get_approvals():
            return JSONResponse(_build_approvals_snapshot())

        @app.post("/api/approvals/{request_id}/approve")
        def approve_pending(request_id: str):
            result = approve_request(request_id)
            return JSONResponse({"result": result, "approvals": _build_approvals_snapshot()})

        @app.post("/api/approvals/{request_id}/reject")
        def reject_pending(request_id: str):
            result = reject_request(request_id)
            return JSONResponse({"result": result, "approvals": _build_approvals_snapshot()})

        @app.get("/api/activity")
        def get_activity_feed():
            return JSONResponse(_build_activity_snapshot())

        @app.post("/api/memory/fact", dependencies=[Depends(_require_auth)])
        async def update_memory_fact(request: Request):
            body = await request.json()
            return JSONResponse({"result": _update_memory_fact(body.get("key", ""), body.get("value", ""))})

        @app.delete("/api/memory/fact", dependencies=[Depends(_require_auth)])
        async def delete_memory_fact(request: Request):
            body = await request.json()
            return JSONResponse({"result": _delete_memory_fact(body.get("key", ""))})

        @app.post("/api/memory/preference", dependencies=[Depends(_require_auth)])
        async def update_memory_preference(request: Request):
            body = await request.json()
            return JSONResponse({
                "result": _update_memory_preference(body.get("category", ""), body.get("key", ""), body.get("value", ""))
            })

        @app.delete("/api/memory/preference", dependencies=[Depends(_require_auth)])
        async def delete_memory_preference(request: Request):
            body = await request.json()
            return JSONResponse({"result": _delete_memory_preference(body.get("category", ""), body.get("key", ""))})

        @app.post("/api/memory/contact", dependencies=[Depends(_require_auth)])
        async def update_memory_contact(request: Request):
            body = await request.json()
            return JSONResponse({"result": _update_memory_contact(body.get("name", ""), body.get("phone", ""), body.get("label", ""))})

        @app.delete("/api/memory/contact", dependencies=[Depends(_require_auth)])
        async def delete_memory_contact(request: Request):
            body = await request.json()
            return JSONResponse({"result": _delete_memory_contact(body.get("name", ""))})

        # ── WebSocket /ws — full state push on connect ────────────────────────
        @app.websocket("/ws")
        async def websocket_endpoint(websocket: WebSocket):
            import asyncio
            import psutil
            from pathlib import Path as _Path

            # Auth: accept ?token= query param
            token_qp = websocket.query_params.get("token", "")
            if DASHBOARD_TOKEN != "change_me" and token_qp != DASHBOARD_TOKEN:
                await websocket.close(code=1008)
                return

            await websocket.accept()

            # Push full state immediately on connect
            try:
                cpu_temp = None
                try:
                    raw = _Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()
                    cpu_temp = round(int(raw) / 1000.0, 1)
                except Exception:
                    pass
                ram = psutil.virtual_memory()
                disk = psutil.disk_usage("/")
                init_payload = {
                    "type": "init",
                    "state": getattr(state, "current_mode", "idle"),
                    "last_transcript": getattr(state, "last_transcript", ""),
                    "last_response": getattr(state, "last_response", ""),
                    "cpu_temp": cpu_temp,
                    "ram_pct": round(ram.percent, 1),
                    "disk_free_mb": round(disk.free / 1024 / 1024),
                    "uptime_s": round(time.time() - _dashboard_start_time),
                    "throttled": None,
                    "ollama_online": False,
                }
                await websocket.send_text(json.dumps(init_payload))
            except Exception as e:
                logger.error("WS init push error: %s", e)

            with _ws_clients_lock:
                _ws_clients.add(websocket)

            try:
                while True:
                    try:
                        await asyncio.wait_for(websocket.receive_text(), timeout=30)
                    except asyncio.TimeoutError:
                        await websocket.send_text('{"type":"ping"}')
            except WebSocketDisconnect:
                pass
            except Exception:
                pass
            finally:
                with _ws_clients_lock:
                    _ws_clients.discard(websocket)

        # ── Dashboard HTML ────────────────────────────────────────────────────
        @app.get("/", response_class=HTMLResponse)
        def dashboard():
            name      = cfg.get("user", "name",      default="Sir")
            ai_model  = cfg.get("ai",   "model",     default="gemini-2.5-flash")
            groq_model= cfg.get("stt",  "groq_model",default="whisper-large-v3-turbo")

            return HTMLResponse(f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Jarvis</title>
<link href="https://fonts.googleapis.com/css2?family=DM+Sans:wght@300;400;500;600&family=DM+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
*,*::before,*::after{{box-sizing:border-box;margin:0;padding:0}}
:root{{
  --bg:#f4f2ee;
  --surface:#ffffff;
  --border:#e2dfd8;
  --text:#1a1a1a;
  --muted:#888780;
  --accent:#1a1a1a;
  --green:#16a34a;
  --amber:#d97706;
  --red:#dc2626;
  --tag:#f0ede6;
}}
body{{background:var(--bg);color:var(--text);font-family:'DM Sans',sans-serif;min-height:100vh;padding:18px 22px}}

/* HEADER */
.header{{display:flex;align-items:center;justify-content:space-between;margin-bottom:16px;padding-bottom:14px;border-bottom:1px solid var(--border)}}
.brand{{display:flex;align-items:center;gap:11px}}
.brand-mark{{width:36px;height:36px;background:var(--accent);border-radius:9px;display:flex;align-items:center;justify-content:center;color:#fff;font-weight:700;font-size:14px;flex-shrink:0}}
.brand-name{{font-size:19px;font-weight:600;letter-spacing:-0.3px}}
.brand-sub{{font-size:10px;color:var(--muted);font-family:'DM Mono',monospace;margin-top:1px}}
.hdr-right{{display:flex;align-items:center;gap:8px}}
.badge{{display:flex;align-items:center;gap:5px;font-size:10px;font-family:'DM Mono',monospace;padding:4px 10px;background:var(--surface);border:1px solid var(--border);border-radius:20px;color:var(--muted)}}
.dot{{width:5px;height:5px;border-radius:50%;background:var(--green)}}
.clock{{font-family:'DM Mono',monospace;font-size:18px;font-weight:500}}

/* STATS */
.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:14px}}
.sc{{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:13px 15px}}
.sc-label{{font-size:10px;font-family:'DM Mono',monospace;color:var(--muted);letter-spacing:1.5px;text-transform:uppercase;margin-bottom:7px}}
.sc-val{{font-size:24px;font-weight:600;letter-spacing:-.8px;line-height:1}}
.sc-sub{{font-size:11px;color:var(--muted);margin-top:3px}}
.sc-bar{{height:3px;background:var(--border);border-radius:2px;margin-top:9px;overflow:hidden}}
.sc-fill{{height:100%;border-radius:2px;transition:width 1s ease;background:var(--accent)}}
.sc-fill.warn{{background:var(--amber)}}
.sc-fill.good{{background:var(--green)}}
.warn{{color:var(--amber)}}
.good{{color:var(--green)}}
.danger{{color:var(--red)}}

/* LAYOUT */
.layout{{display:grid;grid-template-columns:1fr 1.85fr 1.25fr;gap:13px;align-items:start}}
.col{{display:flex;flex-direction:column;gap:11px}}
.card{{background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:17px}}
.card-label{{font-size:10px;font-family:'DM Mono',monospace;color:var(--muted);letter-spacing:1.5px;text-transform:uppercase;margin-bottom:12px}}

/* NOW PLAYING */
.np{{background:var(--accent);border-radius:10px;padding:13px;color:#fff}}
.np-micro{{font-size:9px;opacity:.5;font-family:'DM Mono',monospace;letter-spacing:2px;margin-bottom:7px}}
.np-song{{font-size:15px;font-weight:600;margin-bottom:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.np-track{{height:2px;background:rgba(255,255,255,.2);border-radius:1px;margin-top:10px}}
.np-fill{{height:100%;width:0%;background:#fff;border-radius:1px;transition:width 5s linear}}
.np-empty{{font-size:12px;color:var(--muted)}}

/* TIMERS */
.timer-card{{display:flex;align-items:center;gap:9px;padding:8px;background:var(--tag);border-radius:9px;margin-bottom:7px;border:1px solid var(--border)}}
.timer-card:last-child{{margin-bottom:0}}
.timer-ring{{position:relative;width:36px;height:36px;flex-shrink:0}}
.timer-ring svg{{width:36px;height:36px;transform:rotate(-90deg)}}
.timer-pct{{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;font-size:8px;font-family:'DM Mono',monospace;font-weight:500}}
.timer-name{{font-size:12px;font-weight:500}}
.timer-left{{font-size:10px;color:var(--muted);font-family:'DM Mono',monospace;margin-top:1px}}
.no-data{{font-size:12px;color:var(--muted)}}

/* CHAT */
.chat-log{{display:flex;flex-direction:column;gap:10px;max-height:320px;overflow-y:auto;padding-right:4px}}
.chat-log::-webkit-scrollbar{{width:3px}}
.chat-log::-webkit-scrollbar-thumb{{background:var(--border);border-radius:2px}}
.brow{{display:flex;gap:8px;align-items:flex-end}}
.brow.you{{flex-direction:row-reverse}}
.av{{width:26px;height:26px;border-radius:50%;flex-shrink:0;display:flex;align-items:center;justify-content:center;font-size:10px;font-weight:600}}
.av.j{{background:var(--accent);color:#fff}}
.av.u{{background:var(--tag);color:var(--muted);border:1px solid var(--border)}}
.bbl{{max-width:78%;padding:9px 13px;border-radius:14px;font-size:13px;line-height:1.5}}
.bbl.j{{background:var(--tag);color:var(--text);border-bottom-left-radius:4px}}
.bbl.u{{background:var(--accent);color:#fff;border-bottom-right-radius:4px}}
.bbl.thinking{{opacity:.5;font-style:italic}}

/* INPUT ROW */
.input-row{{display:flex;gap:7px;margin-top:12px;padding-top:12px;border-top:1px solid var(--border)}}
.cmd{{flex:1;background:var(--tag);border:1px solid var(--border);border-radius:22px;padding:8px 14px;font-family:'DM Sans',sans-serif;font-size:13px;color:var(--text);outline:none;transition:border-color .2s}}
.cmd:focus{{border-color:var(--accent)}}
.cmd::placeholder{{color:var(--muted)}}
.btn-send{{width:36px;height:36px;border-radius:50%;background:var(--accent);border:none;cursor:pointer;display:flex;align-items:center;justify-content:center;color:#fff;font-size:14px;flex-shrink:0;transition:opacity .2s}}
.btn-send:hover{{opacity:.8}}
.btn-mic{{width:36px;height:36px;border-radius:50%;background:var(--surface);border:1.5px solid var(--border);cursor:pointer;display:flex;align-items:center;justify-content:center;flex-shrink:0;transition:all .2s}}
.btn-mic:hover{{border-color:var(--accent);background:var(--tag)}}
.btn-mic.listening{{background:var(--red);border-color:var(--red);animation:mic-pulse 1s ease-in-out infinite}}
.btn-mic.listening svg{{fill:#fff}}
@keyframes mic-pulse{{0%,100%{{box-shadow:0 0 0 0 rgba(220,38,38,.4)}}50%{{box-shadow:0 0 0 8px rgba(220,38,38,0)}}}}
.mic-toast{{position:fixed;bottom:22px;left:50%;transform:translateX(-50%);background:var(--accent);color:#fff;padding:8px 20px;border-radius:22px;font-size:12px;font-family:'DM Mono',monospace;letter-spacing:1px;opacity:0;transition:opacity .3s;pointer-events:none;z-index:999}}
.mic-toast.show{{opacity:1}}

/* QUICK ACTIONS — 4-col compact */
.qa-grid{{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}}
.qa{{background:var(--tag);border:1px solid var(--border);border-radius:9px;padding:10px 6px;cursor:pointer;text-align:center;transition:all .15s;font-family:'DM Sans',sans-serif;width:100%}}
.qa:hover{{background:var(--accent);color:#fff;border-color:var(--accent)}}
.qa-icon{{font-size:16px;margin-bottom:4px}}
.qa-name{{font-size:10px;font-weight:600;line-height:1.2}}

/* SCHEDULE */
.ev{{display:flex;gap:10px;align-items:flex-start;padding:7px 0;border-bottom:1px solid var(--border)}}
.ev:last-child{{border-bottom:none}}
.ev-time{{font-family:'DM Mono',monospace;font-size:10px;color:var(--muted);width:34px;flex-shrink:0;padding-top:2px}}
.ev-dot{{width:7px;height:7px;border-radius:50%;margin-top:3px;flex-shrink:0}}
.ev-title{{font-size:12px;font-weight:500}}
.ev-sub{{font-size:10px;color:var(--muted);margin-top:1px}}

/* COMMON */
.stack{{display:flex;flex-direction:column;gap:8px}}
.mini{{padding:9px 11px;border:1px solid var(--border);border-radius:9px;background:var(--tag)}}
.mini-title{{font-size:11px;font-weight:600;margin-bottom:3px}}
.mini-sub{{font-size:11px;color:var(--muted);line-height:1.4}}
.inline-row{{display:flex;gap:7px;align-items:center}}
.mini-input{{flex:1;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12px;outline:none;font-family:'DM Sans',sans-serif;color:var(--text)}}
.mini-input:focus{{border-color:var(--accent)}}
.mini-select{{flex:1;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:7px 9px;font-size:12px;outline:none;color:var(--text)}}
.mini-btn{{background:var(--accent);color:#fff;border:none;border-radius:8px;padding:7px 11px;font-size:11px;cursor:pointer;font-family:'DM Sans',sans-serif;white-space:nowrap}}
.mini-btn:hover{{opacity:.85}}
.mini-btn.secondary{{background:var(--surface);color:var(--text);border:1px solid var(--border)}}
.toggle-row{{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:7px 9px;border:1px solid var(--border);border-radius:8px;background:var(--tag)}}
.toggle-row input{{width:15px;height:15px;cursor:pointer;accent-color:var(--accent)}}
.section-note{{font-size:11px;color:var(--muted);line-height:1.4;margin-bottom:10px}}

/* PLUGINS */
.plug{{display:flex;align-items:center;gap:8px;padding:7px 0;border-bottom:1px solid var(--border)}}
.plug:last-child{{border-bottom:none}}
.plug-icon{{width:28px;height:28px;border-radius:7px;background:var(--tag);display:flex;align-items:center;justify-content:center;font-size:12px;flex-shrink:0;border:1px solid var(--border)}}
.plug-name{{font-size:12px;font-weight:500;flex:1}}
.plug-tools{{font-size:10px;color:var(--muted);font-family:'DM Mono',monospace}}
.plug-badge{{font-size:9px;font-family:'DM Mono',monospace;padding:2px 7px;border-radius:20px;flex-shrink:0}}
.plug-badge.on{{background:rgba(22,163,74,.08);color:var(--green);border:1px solid rgba(22,163,74,.2)}}

/* RIGHT PANEL TABS */
.panel-tabs{{display:flex;gap:2px;margin-bottom:13px;background:var(--tag);border-radius:9px;padding:3px;border:1px solid var(--border)}}
.ptab{{flex:1;padding:5px 4px;font-size:10px;font-family:'DM Mono',monospace;border:none;cursor:pointer;border-radius:7px;background:transparent;color:var(--muted);transition:all .15s;letter-spacing:.5px;text-transform:uppercase}}
.ptab.active{{background:var(--surface);color:var(--text);box-shadow:0 1px 3px rgba(0,0,0,.07)}}
.ppane{{display:none}}
.ppane.active{{display:block}}

/* MEMORY SUBTABS */
.mem-tabs{{display:flex;gap:0;margin-bottom:11px;border-bottom:1px solid var(--border)}}
.mtab{{padding:5px 11px;font-size:11px;font-family:'DM Mono',monospace;border:none;cursor:pointer;background:transparent;color:var(--muted);border-bottom:2px solid transparent;margin-bottom:-1px;transition:all .15s}}
.mtab.active{{color:var(--text);border-bottom-color:var(--accent)}}
.mpane{{display:none}}
.mpane.active{{display:block}}

/* MEMORY ITEMS */
.mem-item{{display:flex;align-items:flex-start;justify-content:space-between;gap:7px;padding:6px 0;border-bottom:1px solid var(--border)}}
.mem-item:last-child{{border-bottom:none}}
.mem-item-text{{flex:1;min-width:0}}
.mem-item-key{{font-size:11px;font-weight:600}}
.mem-item-val{{font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.mem-del{{background:none;border:none;cursor:pointer;color:var(--muted);padding:2px 5px;border-radius:4px;font-size:13px;line-height:1;flex-shrink:0}}
.mem-del:hover{{background:#fef2f2;color:var(--red)}}
.mem-list{{max-height:190px;overflow-y:auto;margin-top:9px}}
.mem-list::-webkit-scrollbar{{width:3px}}
.mem-list::-webkit-scrollbar-thumb{{background:var(--border);border-radius:2px}}
.mem-cat{{font-size:10px;font-family:'DM Mono',monospace;color:var(--muted);letter-spacing:1px;text-transform:uppercase;margin:8px 0 3px}}
.add-form{{background:var(--tag);border:1px solid var(--border);border-radius:9px;padding:10px;margin-bottom:10px;display:flex;flex-direction:column;gap:6px}}
.add-form-label{{font-size:10px;font-family:'DM Mono',monospace;color:var(--muted);letter-spacing:.5px;text-transform:uppercase}}
.add-form .mini-input{{width:100%}}
.add-form .mini-select{{width:100%}}
.mem-search{{width:100%;background:var(--tag);border:1px solid var(--border);border-radius:8px;padding:7px 10px;font-size:12px;outline:none;font-family:'DM Sans',sans-serif;color:var(--text);margin-bottom:10px}}
.mem-search:focus{{border-color:var(--accent)}}

/* SCROLLABLE PANE */
.pscroll{{max-height:calc(100vh - 260px);overflow-y:auto;padding-right:2px}}
.pscroll::-webkit-scrollbar{{width:3px}}
.pscroll::-webkit-scrollbar-thumb{{background:var(--border);border-radius:2px}}
</style>
</head>
<body>
<div class="mic-toast" id="mic-toast">&#9679; Listening...</div>

<!-- HEADER -->
<div class="header">
  <div class="brand">
    <div class="brand-mark">J.</div>
    <div>
      <div class="brand-name">Jarvis</div>
      <div class="brand-sub">{ai_model} &middot; {groq_model}</div>
    </div>
  </div>
  <div class="hdr-right">
    <div class="badge"><div class="dot"></div>Online</div>
    <div class="badge"><div class="dot"></div>Wake word</div>
    <div class="badge"><div class="dot"></div>Groq STT</div>
    <div class="clock" id="clock">--:--</div>
  </div>
</div>

<!-- STATS -->
<div class="stats">
  <div class="sc"><div class="sc-label">CPU</div><div class="sc-val" id="cpu-val">--%</div><div class="sc-sub" id="cpu-sub">Processor</div><div class="sc-bar"><div class="sc-fill" id="cpu-bar" style="width:0"></div></div></div>
  <div class="sc"><div class="sc-label">Memory</div><div class="sc-val" id="ram-val">--%</div><div class="sc-sub" id="ram-sub">RAM</div><div class="sc-bar"><div class="sc-fill" id="ram-bar" style="width:0"></div></div></div>
  <div class="sc"><div class="sc-label">Battery</div><div class="sc-val good" id="bat-val">--%</div><div class="sc-sub" id="bat-sub">Power</div><div class="sc-bar"><div class="sc-fill good" id="bat-bar" style="width:0"></div></div></div>
  <div class="sc"><div class="sc-label">Disk free</div><div class="sc-val" id="disk-val">-- GB</div><div class="sc-sub" id="disk-sub">Storage</div><div class="sc-bar"><div class="sc-fill" id="disk-bar" style="width:0"></div></div></div>
</div>

<!-- LAYOUT -->
<div class="layout">

  <!-- LEFT -->
  <div class="col">
    <div class="card">
      <div class="card-label">Now playing</div>
      <div id="np-wrap"><div class="np-empty">Nothing playing</div></div>
    </div>
    <div class="card">
      <div class="card-label">Active timers</div>
      <div id="timers-wrap"><div class="no-data">No active timers</div></div>
    </div>
    <div class="card">
      <div class="card-label">Today&rsquo;s schedule</div>
      <div id="sched-wrap"><div class="no-data">Ask Jarvis for your schedule</div></div>
    </div>
  </div>

  <!-- CENTER -->
  <div class="col">
    <div class="card">
      <div class="card-label">Command interface</div>
      <div class="chat-log" id="chat-log">
        <div class="brow"><div class="av j">J</div><div class="bbl j">All systems operational. How can I help you, {name}?</div></div>
      </div>
      <div class="input-row">
        <input class="cmd" id="cmd-input" placeholder="Type a command, {name}..." />
        <button class="btn-mic" id="mic-btn" onclick="startListen()" title="Speak">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="#1a1a1a"><path d="M12 1a4 4 0 0 0-4 4v6a4 4 0 0 0 8 0V5a4 4 0 0 0-4-4zm-2 4a2 2 0 0 1 4 0v6a2 2 0 0 1-4 0V5zm-4 6a6 6 0 0 0 12 0h2a8 8 0 0 1-7 7.93V21h2v2H9v-2h2v-2.07A8 8 0 0 1 4 11H6z"/></svg>
        </button>
        <button class="btn-send" onclick="sendCmd()">&#10148;</button>
      </div>
    </div>
    <div class="card">
      <div class="card-label">Quick actions</div>
      <div class="qa-grid">
        <button class="qa" onclick="quickSend('good morning')"><div class="qa-icon">&#9728;</div><div class="qa-name">Morning</div></button>
        <button class="qa" onclick="quickSend('focus mode')"><div class="qa-icon">&#9673;</div><div class="qa-name">Focus</div></button>
        <button class="qa" onclick="quickSend('take a screenshot')"><div class="qa-icon">&#9635;</div><div class="qa-name">Screenshot</div></button>
        <button class="qa" onclick="quickSend('what is my cpu and ram usage')"><div class="qa-icon">&#9729;</div><div class="qa-name">System</div></button>
        <button class="qa" onclick="quickSend('what is the news today')"><div class="qa-icon">&#128240;</div><div class="qa-name">News</div></button>
        <button class="qa" onclick="quickSend('what is the weather')"><div class="qa-icon">&#127780;</div><div class="qa-name">Weather</div></button>
        <button class="qa" onclick="quickSend('pause music')"><div class="qa-icon">&#9646;&#9646;</div><div class="qa-name">Pause</div></button>
        <button class="qa" onclick="quickSend('what is on my schedule today')"><div class="qa-icon">&#128197;</div><div class="qa-name">Calendar</div></button>
        <button class="qa" onclick="quickSend('read my unread emails')"><div class="qa-icon">&#128233;</div><div class="qa-name">Emails</div></button>
        <button class="qa" onclick="quickSend('what are my active timers')"><div class="qa-icon">&#9203;</div><div class="qa-name">Timers</div></button>
        <button class="qa" onclick="quickSend('what do you know about me')"><div class="qa-icon">&#128218;</div><div class="qa-name">Memory</div></button>
        <button class="qa" onclick="quickSend('wind down')"><div class="qa-icon">&#127769;</div><div class="qa-name">Wind down</div></button>
      </div>
    </div>
  </div>

  <!-- RIGHT — tabbed panel -->
  <div class="col">
    <div class="card">
      <div class="panel-tabs">
        <button class="ptab active" onclick="switchPanel('memory',this)">Memory</button>
        <button class="ptab" onclick="switchPanel('diag',this)">Diag</button>
        <button class="ptab" onclick="switchPanel('settings',this)">Settings</button>
        <button class="ptab" onclick="switchPanel('more',this)">More</button>
      </div>

      <!-- MEMORY -->
      <div class="ppane active" id="ppane-memory">
        <input class="mem-search" id="memory-search" placeholder="Search all memory..." oninput="searchMemory()">
        <div class="mem-tabs">
          <button class="mtab active" onclick="switchMemTab('facts',this)">Facts</button>
          <button class="mtab" onclick="switchMemTab('prefs',this)">Preferences</button>
          <button class="mtab" onclick="switchMemTab('contacts',this)">Contacts</button>
        </div>

        <div class="mpane active" id="mpane-facts">
          <div class="add-form">
            <div class="add-form-label">Add fact</div>
            <input class="mini-input" id="mf-key" placeholder="Key (e.g. deadline)">
            <input class="mini-input" id="mf-val" placeholder="Value (e.g. Friday)">
            <div class="inline-row" style="margin-top:2px">
              <button class="mini-btn" onclick="saveFact()" style="flex:1">Save fact</button>
              <button class="mini-btn secondary" onclick="exportConversation()">Export chat</button>
            </div>
          </div>
          <div class="mem-list" id="facts-list"><div class="mini-sub">Loading...</div></div>
        </div>

        <div class="mpane" id="mpane-prefs">
          <div class="add-form">
            <div class="add-form-label">Add preference</div>
            <select class="mini-select" id="mp-cat">
              <option value="">Category...</option>
              <option value="communication">Communication</option>
              <option value="work">Work</option>
              <option value="personal">Personal</option>
              <option value="habits">Habits</option>
              <option value="people">People</option>
              <option value="food">Food</option>
              <option value="music">Music</option>
              <option value="health">Health</option>
              <option value="hobbies">Hobbies</option>
              <option value="preferences">Preferences</option>
            </select>
            <input class="mini-input" id="mp-key" placeholder="Key (e.g. coffee_brand)">
            <input class="mini-input" id="mp-val" placeholder="Value (e.g. Nescafe)">
            <button class="mini-btn" onclick="savePref()" style="margin-top:2px;width:100%">Save preference</button>
          </div>
          <div class="mem-list" id="prefs-list"><div class="mini-sub">Loading...</div></div>
        </div>

        <div class="mpane" id="mpane-contacts">
          <div class="add-form">
            <div class="add-form-label">Add contact</div>
            <input class="mini-input" id="mc-name" placeholder="Name (e.g. mom)">
            <input class="mini-input" id="mc-phone" placeholder="Phone (+91...)">
            <input class="mini-input" id="mc-label" placeholder="Label (optional)">
            <button class="mini-btn" onclick="saveContact()" style="margin-top:2px;width:100%">Save contact</button>
          </div>
          <div class="mem-list" id="contacts-list"><div class="mini-sub">Loading...</div></div>
        </div>
      </div>

      <!-- DIAGNOSTICS -->
      <div class="ppane" id="ppane-diag">
        <div class="pscroll">
          <div class="stack" id="diag-wrap"><div class="mini"><div class="mini-title">Loading diagnostics...</div></div></div>
          <div style="margin-top:13px">
            <div class="card-label" style="margin-bottom:8px">Plugins</div>
            <div class="stack" id="capability-wrap"><div class="mini"><div class="mini-title">Loading...</div></div></div>
          </div>
        </div>
      </div>

      <!-- SETTINGS -->
      <div class="ppane" id="ppane-settings">
        <div class="pscroll">
          <div class="section-note">Edit runtime settings and persist to config.</div>
          <div class="stack">
            <div class="inline-row">
              <input class="mini-input" id="setting-ai-model" placeholder="AI model">
              <input class="mini-input" id="setting-ai-max-history" type="number" min="1" placeholder="Max history">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-user-name" placeholder="User name">
              <input class="mini-input" id="setting-default-city" placeholder="Default city">
            </div>
            <div class="inline-row">
              <select class="mini-select" id="setting-stt-engine"><option value="whisper">whisper</option><option value="google">google</option></select>
              <input class="mini-input" id="setting-stt-listen-timeout" type="number" min="0" placeholder="Listen timeout">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-stt-phrase-time-limit" type="number" min="0" placeholder="Phrase limit">
              <select class="mini-select" id="setting-tts-engine"><option value="kokoro">kokoro</option><option value="edge">edge</option><option value="pyttsx3">pyttsx3</option></select>
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-wake-keyword" placeholder="Wake keyword">
              <input class="mini-input" id="setting-followup-retries" type="number" min="0" placeholder="Follow-up retries">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-server-host" placeholder="Server host">
              <input class="mini-input" id="setting-server-port" type="number" min="1" max="65535" placeholder="Port">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-ntfy-topic" placeholder="ntfy topic">
              <input class="mini-input" id="setting-rate-limit" type="number" min="0" placeholder="Max req/min">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-metrics-export-interval" type="number" min="0" placeholder="Metrics interval">
              <input class="mini-input" id="setting-backup-interval-hours" type="number" min="0" placeholder="Backup hours">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-backup-keep-count" type="number" min="0" placeholder="Backup keep">
              <input class="mini-input" id="setting-retention-history-days" type="number" min="0" placeholder="History days">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-retention-logs-days" type="number" min="0" placeholder="Log days">
              <input class="mini-input" id="setting-health-cpu-threshold" type="number" min="0" placeholder="CPU thresh %">
            </div>
            <div class="inline-row">
              <input class="mini-input" id="setting-health-memory-threshold" type="number" min="0" placeholder="Mem thresh MB">
              <input class="mini-input" id="setting-health-disk-threshold" type="number" min="0" placeholder="Disk thresh GB">
            </div>
            <input class="mini-input" id="setting-health-battery-threshold" type="number" min="0" placeholder="Battery threshold %">
            <div class="toggle-row"><div class="mini-title">Wake word</div><input type="checkbox" id="setting-wake-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Dashboard</div><input type="checkbox" id="setting-server-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Autoreply</div><input type="checkbox" id="setting-autoreply-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Metrics</div><input type="checkbox" id="setting-metrics-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Rate limiting</div><input type="checkbox" id="setting-rate-limit-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Health monitor</div><input type="checkbox" id="setting-health-enabled"></div>
            <div class="toggle-row"><div class="mini-title">Backups</div><input type="checkbox" id="setting-backup-enabled"></div>
            <button class="mini-btn" onclick="saveSettings()" style="width:100%">Save settings</button>
          </div>
        </div>
      </div>

      <!-- MORE -->
      <div class="ppane" id="ppane-more">
        <div class="pscroll">
          <div class="card-label" style="margin-bottom:8px">Permissions</div>
          <div class="section-note">Confirmation rules for outbound actions.</div>
          <div class="stack" id="permission-wrap"><div class="mini"><div class="mini-title">Loading...</div></div></div>
          <button class="mini-btn" onclick="savePermissions()" style="width:100%;margin:9px 0 16px">Save permissions</button>

          <div class="card-label" style="margin-bottom:8px">Pending approvals</div>
          <div class="stack" id="approval-wrap"><div class="mini"><div class="mini-sub">No pending approvals.</div></div></div>

          <div class="card-label" style="margin:14px 0 8px">Activity</div>
          <div class="stack" id="activity-wrap"><div class="mini"><div class="mini-sub">Loading activity...</div></div></div>
        </div>
      </div>

    </div>
  </div>

</div>

<script>
// ── Clock
function tick(){{const n=new Date();document.getElementById('clock').textContent=[n.getHours(),n.getMinutes()].map(x=>String(x).padStart(2,'0')).join(':');}}
tick();setInterval(tick,1000);

// ── Toast
function toast(msg,ms=2500){{const t=document.getElementById('mic-toast');t.textContent=msg;t.classList.add('show');clearTimeout(t._tid);t._tid=setTimeout(()=>t.classList.remove('show'),ms);}}

// ── Tab switching
function switchPanel(name,btn){{
  document.querySelectorAll('.ptab').forEach(b=>b.classList.remove('active'));
  document.querySelectorAll('.ppane').forEach(p=>p.classList.remove('active'));
  btn.classList.add('active');
  document.getElementById('ppane-'+name).classList.add('active');
  if(name==='memory') loadMemory(document.getElementById('memory-search').value.trim());
  if(name==='diag') loadDiagnostics();
  if(name==='settings') loadSettings();
  if(name==='more'){{ loadPermissions(); loadApprovals(); loadActivity(); }}
}}
function switchMemTab(name,btn){{
  document.querySelectorAll('.mtab').forEach(b=>b.classList.remove('active'));
  document.querySelectorAll('.mpane').forEach(p=>p.classList.remove('active'));
  btn.classList.add('active');
  document.getElementById('mpane-'+name).classList.add('active');
}}

// ── Chat
function appendBubble(role,text){{
  const log=document.getElementById('chat-log');
  const isYou=role==='user';
  const div=document.createElement('div');
  div.className='brow'+(isYou?' you':'');
  div.innerHTML=`<div class="av ${{isYou?'u':'j'}}">${{isYou?'Y':'J'}}</div><div class="bbl ${{isYou?'u':'j'}}">${{text}}</div>`;
  log.appendChild(div);log.scrollTop=log.scrollHeight;
  return div.querySelector('.bbl');
}}

async function sendCmd(){{
  const inp=document.getElementById('cmd-input');
  const text=inp.value.trim();if(!text)return;
  inp.value='';inp.disabled=true;
  appendBubble('user',text);
  const bbl=appendBubble('assistant','...');bbl.classList.add('thinking');
  try{{
    const res=await fetch('/api/command',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{text}})}});
    const data=await res.json();
    bbl.textContent=data.response;bbl.classList.remove('thinking');
  }}catch(e){{bbl.textContent='Connection error.';bbl.classList.remove('thinking');}}
  inp.disabled=false;inp.focus();
}}
function quickSend(text){{document.getElementById('cmd-input').value=text;sendCmd();}}
document.getElementById('cmd-input').addEventListener('keydown',e=>{{if(e.key==='Enter')sendCmd();}});

// ── Memory rendering
function _q(s){{return(s||'').replace(/"/g,'&quot;');}}

function renderFacts(facts){{
  const el=document.getElementById('facts-list');
  if(!facts||!facts.length){{el.innerHTML='<div class="mini-sub">No saved facts yet.</div>';return;}}
  el.innerHTML=facts.map(f=>`<div class="mem-item"><div class="mem-item-text"><div class="mem-item-key">${{f.key}}</div><div class="mem-item-val">${{f.value}}</div></div><button class="mem-del" data-key="${{_q(f.key)}}" onclick="deleteFact(this.dataset.key)">&#215;</button></div>`).join('');
}}
function renderPrefs(preferences){{
  const el=document.getElementById('prefs-list');
  const entries=Object.entries(preferences||{{}});
  if(!entries.length){{el.innerHTML='<div class="mini-sub">No saved preferences yet.</div>';return;}}
  el.innerHTML=entries.map(([cat,items])=>`<div class="mem-cat">${{cat}}</div>`+items.map(item=>`<div class="mem-item"><div class="mem-item-text"><div class="mem-item-key">${{item.key}}</div><div class="mem-item-val">${{item.value}}</div></div><button class="mem-del" data-cat="${{_q(cat)}}" data-key="${{_q(item.key)}}" onclick="deletePref(this.dataset.cat,this.dataset.key)">&#215;</button></div>`).join('')).join('');
}}
function renderContacts(contacts){{
  const el=document.getElementById('contacts-list');
  if(!contacts||!contacts.length){{el.innerHTML='<div class="mini-sub">No saved contacts yet.</div>';return;}}
  el.innerHTML=contacts.map(c=>`<div class="mem-item"><div class="mem-item-text"><div class="mem-item-key">${{c.name}}${{c.label?' <span style="font-weight:400;color:var(--muted)">('+c.label+')</span>':''}}</div><div class="mem-item-val">${{c.phone}}</div></div><button class="mem-del" data-name="${{_q(c.name)}}" onclick="deleteContact(this.dataset.name)">&#215;</button></div>`).join('');
}}
function renderMemory(snap){{renderFacts(snap.facts||[]);renderPrefs(snap.preferences||{{}});renderContacts(snap.contacts||[]);}}

async function loadMemory(query=''){{
  try{{
    const url=query?`/api/memory/search?q=${{encodeURIComponent(query)}}`:'/api/memory';
    renderMemory(await(await fetch(url)).json());
  }}catch(e){{document.getElementById('facts-list').innerHTML='<div class="mini-sub">Memory error.</div>';}}
}}
function searchMemory(){{loadMemory(document.getElementById('memory-search').value.trim());}}

// ── Fact CRUD
async function saveFact(){{
  const key=document.getElementById('mf-key').value.trim();
  const value=document.getElementById('mf-val').value.trim();
  if(!key||!value)return toast('Key and value required.');
  const data=await(await fetch('/api/memory/fact',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{key,value}})}})).json();
  toast(data.result||'Saved.');
  document.getElementById('mf-key').value='';document.getElementById('mf-val').value='';
  loadMemory(document.getElementById('memory-search').value.trim());
}}
async function deleteFact(key){{
  const data=await(await fetch('/api/memory/fact',{{method:'DELETE',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{key}})}})).json();
  toast(data.result||'Deleted.');loadMemory(document.getElementById('memory-search').value.trim());
}}

// ── Pref CRUD
async function savePref(){{
  const category=document.getElementById('mp-cat').value;
  const key=document.getElementById('mp-key').value.trim();
  const value=document.getElementById('mp-val').value.trim();
  if(!category||!key||!value)return toast('Category, key, and value required.');
  const data=await(await fetch('/api/memory/preference',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{category,key,value}})}})).json();
  toast(data.result||'Saved.');
  document.getElementById('mp-cat').value='';document.getElementById('mp-key').value='';document.getElementById('mp-val').value='';
  loadMemory(document.getElementById('memory-search').value.trim());
}}
async function deletePref(category,key){{
  const data=await(await fetch('/api/memory/preference',{{method:'DELETE',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{category,key}})}})).json();
  toast(data.result||'Deleted.');loadMemory(document.getElementById('memory-search').value.trim());
}}

// ── Contact CRUD
async function saveContact(){{
  const name=document.getElementById('mc-name').value.trim();
  const phone=document.getElementById('mc-phone').value.trim();
  const label=document.getElementById('mc-label').value.trim();
  if(!name||!phone)return toast('Name and phone required.');
  const data=await(await fetch('/api/memory/contact',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{name,phone,label}})}})).json();
  toast(data.result||'Saved.');
  document.getElementById('mc-name').value='';document.getElementById('mc-phone').value='';document.getElementById('mc-label').value='';
  loadMemory(document.getElementById('memory-search').value.trim());
}}
async function deleteContact(name){{
  const data=await(await fetch('/api/memory/contact',{{method:'DELETE',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{name}})}})).json();
  toast(data.result||'Deleted.');loadMemory(document.getElementById('memory-search').value.trim());
}}

async function exportConversation(){{
  try{{
    const data=await(await fetch('/api/export/conversation')).json();
    const blob=new Blob([JSON.stringify(data,null,2)],{{type:'application/json'}});
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=url;a.download='jarvis-chat.json';a.click();
    URL.revokeObjectURL(url);toast('Exported.');
  }}catch(e){{toast('Export failed.');}}
}}

// ── Diagnostics
function renderDiagnostics(diag){{
  const env=diag.env||{{}};const caps=diag.caps||{{}};
  const w=(diag.config_warnings||[]).map(w=>`<div class="mini-sub">${{w}}</div>`).join('');
  document.getElementById('diag-wrap').innerHTML=`
    <div class="mini"><div class="mini-title">Server</div><div class="mini-sub">Port ${{diag.server?.active_port??'off'}} &middot; configured ${{diag.server?.configured_port??'?'}}</div></div>
    <div class="mini"><div class="mini-title">API Keys</div><div class="mini-sub">Gemini ${{env.gemini?'&#10003;':'&#10007;'}} &nbsp;Groq ${{env.groq?'&#10003;':'&#10007;'}} &nbsp;Weather ${{env.weather?'&#10003;':'&#10007;'}} &nbsp;News ${{env.news?'&#10003;':'&#10007;'}}</div></div>
    <div class="mini"><div class="mini-title">Capabilities</div><div class="mini-sub">TTS ${{caps.kokoro_tts||caps.edge_tts?'ready':'missing'}} &middot; STT ${{caps.groq_stt?'Groq':'fallback'}} &middot; Wake ${{env.picovoice?'yes':'no key'}}</div></div>
    ${{w?`<div class="mini"><div class="mini-title">Warnings</div>${{w}}</div>`:'<div class="mini"><div class="mini-sub">No config warnings &#10003;</div></div>'}}`;
}}
function renderCapabilities(snap){{
  const plugins=(snap.plugins||[]).map(p=>`<div class="plug"><div class="plug-icon">${{p.name[0].toUpperCase()}}</div><div><div class="plug-name">${{p.name}}</div><div class="plug-tools">${{p.tools.length}} tools</div></div><div class="plug-badge on">ON</div></div>`).join('');
  document.getElementById('capability-wrap').innerHTML=`<div class="mini"><div class="mini-sub">${{snap.plugin_count||0}} plugins &middot; ${{snap.tool_count||0}} tools</div></div>${{plugins}}`;
}}
async function loadDiagnostics(){{
  try{{
    const[d,c]=await Promise.all([fetch('/api/diagnostics'),fetch('/api/capabilities')]);
    renderDiagnostics(await d.json());renderCapabilities(await c.json());
  }}catch(e){{}}
}}

// ── Settings
function renderSettings(s){{
  const g=id=>document.getElementById(id);
  g('setting-ai-model').value=s.ai?.model||'gemini-2.5-flash';
  g('setting-ai-max-history').value=s.ai?.max_history??30;
  g('setting-user-name').value=s.user?.name||'';
  g('setting-default-city').value=s.user?.default_city||'';
  g('setting-stt-engine').value=s.stt?.engine||'whisper';
  g('setting-stt-listen-timeout').value=s.stt?.listen_timeout??4;
  g('setting-stt-phrase-time-limit').value=s.stt?.phrase_time_limit??8;
  g('setting-wake-keyword').value=s.wake_word?.keyword||'jarvis';
  g('setting-wake-enabled').checked=!!s.wake_word?.enabled;
  g('setting-followup-retries').value=s.wake_word?.followup_retries??3;
  g('setting-server-enabled').checked=!!s.server?.enabled;
  g('setting-server-host').value=s.server?.host||'0.0.0.0';
  g('setting-server-port').value=s.server?.port??8000;
  g('setting-tts-engine').value=s.tts?.engine||'kokoro';
  g('setting-ntfy-topic').value=s.notifications?.ntfy_topic||'';
  g('setting-autoreply-enabled').checked=!!s.autoreply?.enabled;
  g('setting-rate-limit-enabled').checked=!!s.security?.rate_limit_enabled;
  g('setting-rate-limit').value=s.security?.max_requests_per_minute??100;
  g('setting-metrics-enabled').checked=!!s.metrics?.enabled;
  g('setting-metrics-export-interval').value=s.metrics?.export_interval??60;
  g('setting-health-enabled').checked=!!s.health_monitor?.enabled;
  g('setting-health-cpu-threshold').value=s.health_monitor?.cpu_threshold??90;
  g('setting-health-memory-threshold').value=s.health_monitor?.memory_threshold_mb??1024;
  g('setting-health-disk-threshold').value=s.health_monitor?.disk_threshold_gb??5;
  g('setting-health-battery-threshold').value=s.health_monitor?.battery_threshold??15;
  g('setting-backup-enabled').checked=!!s.backup?.enabled;
  g('setting-backup-interval-hours').value=s.backup?.interval_hours??24;
  g('setting-backup-keep-count').value=s.backup?.keep_count??7;
  g('setting-retention-history-days').value=s.retention?.conversation_history_days??30;
  g('setting-retention-logs-days').value=s.retention?.logs_days??14;
}}
async function loadSettings(){{try{{renderSettings(await(await fetch('/api/settings')).json());}}catch(e){{toast('Settings load failed.');}}}}
async function saveSettings(){{
  const g=id=>document.getElementById(id);
  const body={{
    ai:{{model:g('setting-ai-model').value.trim(),max_history:+g('setting-ai-max-history').value||30}},
    user:{{name:g('setting-user-name').value.trim(),default_city:g('setting-default-city').value.trim()}},
    stt:{{engine:g('setting-stt-engine').value,listen_timeout:+g('setting-stt-listen-timeout').value||4,phrase_time_limit:+g('setting-stt-phrase-time-limit').value||8}},
    wake_word:{{enabled:g('setting-wake-enabled').checked,keyword:g('setting-wake-keyword').value.trim(),followup_retries:+g('setting-followup-retries').value||3}},
    tts:{{engine:g('setting-tts-engine').value}},
    server:{{enabled:g('setting-server-enabled').checked,host:g('setting-server-host').value.trim(),port:+g('setting-server-port').value||8000}},
    notifications:{{ntfy_topic:g('setting-ntfy-topic').value.trim()}},
    autoreply:{{enabled:g('setting-autoreply-enabled').checked}},
    security:{{rate_limit_enabled:g('setting-rate-limit-enabled').checked,max_requests_per_minute:+g('setting-rate-limit').value||100}},
    metrics:{{enabled:g('setting-metrics-enabled').checked,export_interval:+g('setting-metrics-export-interval').value||60}},
    health_monitor:{{enabled:g('setting-health-enabled').checked,cpu_threshold:+g('setting-health-cpu-threshold').value||90,memory_threshold_mb:+g('setting-health-memory-threshold').value||1024,disk_threshold_gb:+g('setting-health-disk-threshold').value||5,battery_threshold:+g('setting-health-battery-threshold').value||15}},
    backup:{{enabled:g('setting-backup-enabled').checked,interval_hours:+g('setting-backup-interval-hours').value||24,keep_count:+g('setting-backup-keep-count').value||7}},
    retention:{{conversation_history_days:+g('setting-retention-history-days').value||30,logs_days:+g('setting-retention-logs-days').value||14}},
  }};
  try{{const res=await fetch('/api/settings',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(body)}});if(!res.ok)throw 0;renderSettings(await res.json());toast('Settings saved.');}}catch(e){{toast('Save failed.');}}
}}

// ── Permissions
function renderPermissions(snap){{
  const items=(snap.policies||[]).map(p=>`<label class="toggle-row"><div><div class="mini-title">${{p.label}}</div><div class="mini-sub">${{p.description}}</div></div><input type="checkbox" data-policy="${{p.action}}" ${{p.require_confirmation?'checked':''}}></label>`).join('');
  document.getElementById('permission-wrap').innerHTML=items||'<div class="mini"><div class="mini-sub">No policies found.</div></div>';
}}
async function loadPermissions(){{try{{renderPermissions(await(await fetch('/api/permissions')).json());}}catch(e){{}}}}
async function savePermissions(){{
  const updates={{}};
  document.querySelectorAll('#permission-wrap input[data-policy]').forEach(el=>{{updates[el.dataset.policy]=el.checked;}});
  try{{const res=await fetch('/api/permissions',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{updates}})}});if(!res.ok)throw 0;renderPermissions(await res.json());toast('Permissions saved.');}}catch(e){{toast('Save failed.');}}
}}

// ── Approvals
function renderApprovals(snap){{
  const items=(snap.items||[]).map(item=>`<div class="mini"><div class="mini-title">${{item.action}}</div><div class="mini-sub">${{item.preview}}</div><div class="inline-row" style="margin-top:7px"><button class="mini-btn" onclick="approveRequest('${{item.id}}')">Approve</button><button class="mini-btn secondary" onclick="rejectRequest('${{item.id}}')">Reject</button></div></div>`).join('');
  document.getElementById('approval-wrap').innerHTML=items||'<div class="mini"><div class="mini-sub">No pending approvals.</div></div>';
}}
async function loadApprovals(){{try{{renderApprovals(await(await fetch('/api/approvals')).json());}}catch(e){{}}}}
async function approveRequest(id){{try{{renderApprovals((await(await fetch(`/api/approvals/${{id}}/approve`,{{method:'POST'}})).json()).approvals);toast('Approved.');loadActivity();}}catch(e){{toast('Failed.');}}}}
async function rejectRequest(id){{try{{renderApprovals((await(await fetch(`/api/approvals/${{id}}/reject`,{{method:'POST'}})).json()).approvals);toast('Rejected.');loadActivity();}}catch(e){{toast('Failed.');}}}}

// ── Activity
function renderActivity(snap){{
  const items=(snap.items||[]).map(item=>`<div class="mini"><div class="mini-title">${{item.title}} &middot; ${{item.status}}</div><div class="mini-sub">${{item.detail}}</div><div class="mini-sub">${{item.created_at}}</div></div>`).join('');
  document.getElementById('activity-wrap').innerHTML=items||'<div class="mini"><div class="mini-sub">No activity yet.</div></div>';
}}
async function loadActivity(){{try{{renderActivity(await(await fetch('/api/activity')).json());}}catch(e){{}}}}

// ── Mic
let _listening=false;
async function startListen(){{
  if(_listening)return;_listening=true;
  const btn=document.getElementById('mic-btn');btn.classList.add('listening');toast('&#9679; Listening...',10000);
  try{{
    const data=await(await fetch('/api/listen',{{method:'POST'}})).json();
    btn.classList.remove('listening');_listening=false;
    if(data.transcript){{appendBubble('user',data.transcript);appendBubble('assistant',data.response);toast('Done.');}}
    else{{toast(data.response||"Didn't catch that.");}}
    refresh();
  }}catch(e){{btn.classList.remove('listening');_listening=false;toast('Mic error: '+e);}}
}}

// ── Status refresh
let _lastHistLen=1;
async function refresh(){{
  try{{
    const d=await(await fetch('/api/status')).json();const s=d.system||{{}};
    if(s.cpu!=null){{document.getElementById('cpu-val').textContent=s.cpu+'%';document.getElementById('cpu-sub').textContent='Processor';document.getElementById('cpu-bar').style.width=s.cpu+'%';document.getElementById('cpu-bar').className='sc-fill'+(s.cpu>80?' warn':'');document.getElementById('cpu-val').className='sc-val'+(s.cpu>80?' warn':'');}}
    if(s.ram!=null){{document.getElementById('ram-val').textContent=s.ram+'%';document.getElementById('ram-sub').textContent=(s.ram_used||'?')+' / '+(s.ram_total||'?')+' GB';document.getElementById('ram-bar').style.width=s.ram+'%';document.getElementById('ram-bar').className='sc-fill'+(s.ram>75?' warn':'');document.getElementById('ram-val').className='sc-val'+(s.ram>75?' warn':'');}}
    if(s.battery!=null){{document.getElementById('bat-val').textContent=s.battery+'%';document.getElementById('bat-sub').textContent=s.plugged?'Charging':'On battery';document.getElementById('bat-bar').style.width=s.battery+'%';const bc=s.battery<20?'danger':s.battery>40?'good':'warn';document.getElementById('bat-val').className='sc-val '+bc;document.getElementById('bat-bar').className='sc-fill '+(s.battery<20?'warn':'good');}}
    if(s.disk_free!=null){{document.getElementById('disk-val').textContent=s.disk_free+' GB';document.getElementById('disk-sub').textContent=(s.disk||'?')+'% used';document.getElementById('disk-bar').style.width=(s.disk||0)+'%';}}
    const np=document.getElementById('np-wrap');
    if(d.song){{np.innerHTML=`<div class="np"><div class="np-micro">&#9654; NOW STREAMING</div><div class="np-song">${{d.song}}</div><div class="np-track"><div class="np-fill" id="np-fill"></div></div></div>`;setTimeout(()=>{{const f=document.getElementById('np-fill');if(f)f.style.width='60%';}},100);}}
    else{{np.innerHTML='<div class="np-empty">Nothing playing</div>';}}
    const tw=document.getElementById('timers-wrap');
    if(d.timers&&d.timers.length){{tw.innerHTML=d.timers.map(t=>`<div class="timer-card"><div class="timer-ring"><svg viewBox="0 0 42 42"><circle cx="21" cy="21" r="17" fill="none" stroke="#e2dfd8" stroke-width="3"/><circle cx="21" cy="21" r="17" fill="none" stroke="#1a1a1a" stroke-width="3" stroke-dasharray="60 107" stroke-linecap="round"/></svg><div class="timer-pct">--</div></div><div><div class="timer-name">${{t}}</div><div class="timer-left">Active</div></div></div>`).join('');}}
    else{{tw.innerHTML='<div class="no-data">No active timers</div>';}}
    const hist=d.history||[];
    if(hist.length>_lastHistLen){{
      const log=document.getElementById('chat-log');
      hist.slice(_lastHistLen).forEach(m=>{{const isYou=m.role==='user';const div=document.createElement('div');div.className='brow'+(isYou?' you':'');div.innerHTML=`<div class="av ${{isYou?'u':'j'}}">${{isYou?'Y':'J'}}</div><div class="bbl ${{isYou?'u':'j'}}">${{m.content}}</div>`;log.appendChild(div);}});
      log.scrollTop=log.scrollHeight;_lastHistLen=hist.length;
    }}
    if(document.getElementById('ppane-memory').classList.contains('active'))loadMemory(document.getElementById('memory-search').value.trim());
    if(document.getElementById('ppane-diag').classList.contains('active'))loadDiagnostics();
    loadApprovals();
  }}catch(e){{}}
}}

loadSettings();loadPermissions();loadApprovals();loadActivity();loadMemory();loadDiagnostics();
refresh();setInterval(refresh,5000);
</script>
</body>
</html>""")

        while True:
            try:
                uvicorn.run(app, host=host, port=port, log_level="warning")
                break  # clean shutdown
            except Exception as e:
                logger.error("Dashboard server crashed: %s — restarting in 5s", e)
                time.sleep(5)

    except ImportError as e:
        logger.warning("Dashboard unavailable: %s. pip install fastapi uvicorn", e)
    except Exception as e:
        logger.error("Dashboard server error: %s", e)


class DashboardPlugin(Plugin):
    name = "dashboard"

    def startup(self):
        if not cfg.get("server", "enabled", default=False):
            return

        # Find a free port — try requested port first, then 8001, 8002, 8003
        def _find_free_port(start: int, limit: int) -> int:
            for p in range(start, start + limit):
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        s.bind(("0.0.0.0", p))
                        return p
                except OSError:
                    continue
            return start  # fallback to original

        host = cfg.get("server", "host", default="0.0.0.0")
        requested_port = cfg.get("server", "port", default=8000)
        port = _find_free_port(requested_port, 4)

        if port != requested_port:
            logger.warning("Port %d in use — using port %d instead.", requested_port, port)
            print(f"\n  Dashboard: http://localhost:{port} (port {requested_port} was busy)\n")

        # Inject core functions
        from ..core import ai
        from ..core.stt import listen
        from ..core.tts import speak

        global _ask_fn, _speak_fn, _listen_fn
        _ask_fn    = ai.ask
        _speak_fn  = speak
        _listen_fn = listen

        global _server_thread, _server_port
        _server_port = port
        _server_thread = threading.Thread(
            target=_run_server, args=(host, port),
            daemon=True, name="dashboard-server",
        )
        _server_thread.start()

        logger.info("Dashboard started at http://localhost:%d", port)
        print(f"\n  Dashboard: http://localhost:{port}\n")

    def tools(self) -> list[dict]:
        return [
            {
                "name": "open_dashboard",
                "description": "Open the Jarvis web dashboard in the browser.",
                "input_schema": {"type": "object", "properties": {}},
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "open_dashboard":
            if not cfg.get("server", "enabled", default=False):
                return "Dashboard is disabled. Set server.enabled to true in config.yaml and restart."
            port = _server_port or cfg.get("server", "port", default=8000)
            import webbrowser
            webbrowser.open(f"http://localhost:{port}")
            return f"Opening dashboard at http://localhost:{port}."
        return "Unknown dashboard command."
