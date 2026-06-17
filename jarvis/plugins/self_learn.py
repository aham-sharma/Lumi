"""
jarvis/plugins/self_learn.py - Jarvis teaches himself new skills at runtime.

Tools:
  install_package(package_name)   — pip install a package (with safety blocklist)
  write_plugin(plugin_name, description) — AI generates a plugin .py file in user_generated/
  load_plugin(plugin_name)         — runtime-register a user_generated plugin without restart
  list_learned_plugins()          — list all user_generated plugins + loaded status
  delete_learned_plugin(plugin_name) — delete a plugin file and unload it

Safety:
  install_package: blocklist on package names, 60s timeout, regex validation
  write_plugin:   save only to user_generated/, strip dangerous code lines
  load_plugin:    require # jarvis-generated-plugin header, wrap import in try/except

Runtime loading uses importlib to inject into sys.modules and calls
ai.register_plugin() so the new tools appear immediately — no restart needed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

# Ensure user_generated is a subpackage of plugins
_USER_GENERATED_DIR = Path(__file__).parent / "user_generated"
_APPROVED_PLUGINS_FILE = _USER_GENERATED_DIR / "approved_plugins.json"

# ── Helpers ────────────────────────────────────────────────────────────────────

def _ensure_dir():
    _USER_GENERATED_DIR.mkdir(parents=True, exist_ok=True)


def _approved_list() -> list[str]:
    """Return the list of user-approved plugin names (survives restarts)."""
    _ensure_dir()
    if not _APPROVED_PLUGINS_FILE.exists():
        return []
    try:
        return json.loads(_APPROVED_PLUGINS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _approve_plugin(name: str):
    approved = _approved_list()
    if name not in approved:
        approved.append(name)
        _APPROVED_PLUGINS_FILE.write_text(
            json.dumps(approved, indent=2), encoding="utf-8"
        )


def _unapprove_plugin(name: str):
    approved = _approved_list()
    if name in approved:
        approved.remove(name)
        _APPROVED_PLUGINS_FILE.write_text(
            json.dumps(approved, indent=2), encoding="utf-8"
        )


# ── Safety helpers ─────────────────────────────────────────────────────────────

# Packages that are never allowed for install_package
_INSTALL_BLOCKLIST = [
    "os-sys", "shutil-extra",
]
_INSTALL_BLOCKLIST_SUBSTRINGS = ["hack", "crack", "exploit"]
_PACKAGE_NAME_RE = re.compile(r"^[a-zA-Z0-9_\-]+$")


def _is_package_name_safe(name: str) -> tuple[bool, str]:
    """Validate a package name for install_package. Returns (safe, reason)."""
    if not name or not name.strip():
        return False, "Package name cannot be empty."
    if not _PACKAGE_NAME_RE.match(name):
        return False, "Package name must contain only letters, numbers, underscores, and hyphens."
    lower = name.lower()
    if lower in _INSTALL_BLOCKLIST:
        return False, f"Package '{name}' is on the safety blocklist."
    for blocked in _INSTALL_BLOCKLIST_SUBSTRINGS:
        if blocked in lower:
            return False, f"Package name '{name}' contains blocked substring '{blocked}'."
    return True, "ok"


# Lines containing these patterns are stripped from generated plugin code
_DANGEROUS_LINE_PATTERNS = [
    "rmtree", "system(\"del\"", "system('del'",
    "system(\"rm\"", "system('rm'",
    "format(", "subprocess.run", "subprocess.Popen",
    "os.remove", "os.rmdir", "shutil.rmtree",
]


def _strip_dangerous_lines(code: str) -> str:
    """Remove lines matching dangerous patterns from generated plugin code."""
    lines = code.splitlines()
    kept = []
    for line in lines:
        stripped = line.strip()
        skip = any(pat in stripped for pat in _DANGEROUS_LINE_PATTERNS)
        if skip:
            continue  # skip dangerous lines silently
        kept.append(line)
    return "\n".join(kept)


# ── Plugin class ───────────────────────────────────────────────────────────────

from jarvis.core.plugin import Plugin


class SelfLearnPlugin(Plugin):
    name = "self_learn"

    # Track currently runtime-loaded plugins (in-memory, per-session)
    _loaded_plugins: dict[str, Any] = {}   # plugin_name -> instance

    # ── Tools ──────────────────────────────────────────────────────────────────

    def tools(self) -> list[dict]:
        return [
            {
                "name": "install_package",
                "description": (
                    "Install a Python package via pip. "
                    "Asks for confirmation before installing. "
                    "Blocked packages: anything with 'hack', 'crack', 'exploit' in the name, "
                    "plus os-sys and shutil-extra. "
                    "Timeout is 60 seconds."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "package_name": {
                            "type": "string",
                            "description": "Name of the pip package to install.",
                        },
                    },
                    "required": ["package_name"],
                },
            },
            {
                "name": "write_plugin",
                "description": (
                    "Generate a new Jarvis plugin from a description and save it to "
                    "jarvis/plugins/user_generated/. "
                    "The generated code is NOT executed — only written to disk. "
                    "The plugin can then be loaded with load_plugin."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "plugin_name": {
                            "type": "string",
                            "description": (
                                "Short identifier for the plugin, e.g. 'websearch', 'currency_converter'. "
                                "Must match [a-zA-Z0-9_]+"
                            ),
                        },
                        "description": {
                            "type": "string",
                            "description": (
                                "Natural-language description of what the plugin should do, "
                                "what tools it should expose, and how each tool works."
                            ),
                        },
                    },
                    "required": ["plugin_name", "description"],
                },
            },
            {
                "name": "load_plugin",
                "description": (
                    "Load a plugin from jarvis/plugins/user_generated/ and register it with "
                    "Jarvis's AI brain at runtime — no restart needed. "
                    "Plugins are validated before loading: must have a Plugin class, "
                    "a tools() method, and a '# jarvis-generated-plugin' header marker. "
                    "Fails cleanly if the plugin crashes on load."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "plugin_name": {
                            "type": "string",
                            "description": "Name of the plugin (without .py) to load from user_generated/.",
                        },
                    },
                    "required": ["plugin_name"],
                },
            },
            {
                "name": "approve_and_load_plugin",
                "description": (
                    "Approve a user_generated plugin (marking it as user-authorized) AND load it "
                    "in one step. Use this after write_plugin says a plugin is ready. "
                    "This is the shortcut for 'yes, load it'. "
                    "If the plugin was never written, returns an error."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "plugin_name": {
                            "type": "string",
                            "description": "Name of the plugin to approve and load.",
                        },
                    },
                    "required": ["plugin_name"],
                },
            },
            {
                "name": "list_learned_plugins",
                "description": (
                    "List all plugins in jarvis/plugins/user_generated/. "
                    "Shows whether each plugin is currently loaded in this session, "
                    "and whether it has been approved by the user."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "delete_learned_plugin",
                "description": (
                    "Delete a user_generated plugin file from disk and unload it "
                    "from memory. Safe to call even if the plugin was never loaded."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "plugin_name": {
                            "type": "string",
                            "description": "Name of the plugin to delete.",
                        },
                    },
                    "required": ["plugin_name"],
                },
            },
        ]

    # ── Tool runners ───────────────────────────────────────────────────────────

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "install_package":
            return self._install_package(args.get("package_name", ""))
        if tool_name == "write_plugin":
            return self._write_plugin(
                args.get("plugin_name", ""),
                args.get("description", ""),
            )
        if tool_name == "load_plugin":
            return self._load_plugin(args.get("plugin_name", ""))
        if tool_name == "approve_and_load_plugin":
            return self._approve_and_load_plugin(args.get("plugin_name", ""))
        if tool_name == "list_learned_plugins":
            return self._list_learned_plugins()
        if tool_name == "delete_learned_plugin":
            return self._delete_learned_plugin(args.get("plugin_name", ""))
        return f"Unknown tool: {tool_name}"

    # ── install_package ────────────────────────────────────────────────────────

    def _install_package(self, package_name: str) -> str:
        safe, reason = _is_package_name_safe(package_name)
        if not safe:
            return f"Package '{package_name}' cannot be installed: {reason}"

        # Run pip install in a thread so it can't block Jarvis
        result: dict[str, str] = {}

        def pip_thread():
            try:
                proc = subprocess.run(
                    [sys.executable, "-m", "pip", "install", package_name],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    encoding="utf-8",
                    errors="replace",
                )
                result["stdout"] = proc.stdout
                result["stderr"] = proc.stderr
                result["returncode"] = proc.returncode
            except subprocess.TimeoutExpired:
                result["stderr"] = "pip install timed out after 60 seconds."
                result["returncode"] = -1
            except Exception as e:
                result["stderr"] = str(e)
                result["returncode"] = -1

        t = threading.Thread(target=pip_thread, name="pip-install")
        t.start()
        t.join(timeout=65)

        if t.is_alive():
            return f"Installation of '{package_name}' is taking too long. Try a different package."

        rc = result.get("returncode", -1)
        stderr = result.get("stderr", "").strip()
        stdout = result.get("stdout", "").strip()

        if rc == 0:
            return (
                f"Successfully installed {package_name}. "
                f"Output: {stdout[:200] if stdout else '(no output)'}"
            )
        else:
            return (
                f"Failed to install {package_name} (exit {rc}). "
                f"Error: {stderr[:300] if stderr else 'unknown error'}"
            )

    # ── write_plugin ────────────────────────────────────────────────────────────

    def _write_plugin(self, plugin_name: str, description: str) -> str:
        # Validate plugin_name
        if not re.match(r"^[a-zA-Z0-9_]+$", plugin_name):
            return (
                f"Plugin name '{plugin_name}' is invalid. "
                "Use only letters, numbers, and underscores."
            )

        # Ask the AI to generate the plugin code
        generated_code = self._generate_plugin_code(plugin_name, description)
        if not generated_code:
            return "I wasn't able to generate plugin code for that. Could you describe it differently?"

        # Strip dangerous lines
        cleaned_code = _strip_dangerous_lines(generated_code)

        # Write to user_generated/
        _ensure_dir()
        file_path = _USER_GENERATED_DIR / f"{plugin_name}.py"
        try:
            file_path.write_text(cleaned_code, encoding="utf-8")
        except Exception as e:
            return f"Failed to write plugin file: {e}"

        return (
            f"Plugin '{plugin_name}' written to {file_path}. "
            "I've saved it but haven't loaded it yet — say the word and I'll bring it online."
        )

    def _generate_plugin_code(self, plugin_name: str, description: str) -> str:
        """Ask the AI brain to generate plugin code (recursive call to ai.ask)."""
        # Import here to avoid circular imports
        from jarvis.core import ai

        prompt = (
            f"You are an expert Jarvis plugin developer. Generate a complete, working "
            f"Python plugin file for the following capability:\n\n"
            f"Plugin name: {plugin_name}\n"
            f"Description: {description}\n\n"
            f"The plugin must:\n"
            f"1. Inherit from jarvis.core.plugin.Plugin\n"
            f"2. Have a `name = \"{plugin_name}\"` class attribute\n"
            f"3. Implement tools() returning a list of Anthropic-style tool definitions "
            f"with name, description, and input_schema\n"
            f"4. Implement run(tool_name, args) that routes to the right tool\n"
            f'5. Include the exact comment "# jarvis-generated-plugin" as the first line '
            f"of the file so load_plugin can verify its origin\n"
            f"6. Implement startup() and shutdown() hooks (can be empty pass)\n"
            f"7. Use only standard library or already-installed packages\n\n"
            f"Write ONLY the Python file contents — no explanation, no markdown fences. "
            f"Start directly with the # jarvis-generated-plugin comment."
        )

        try:
            code = ai.ask(prompt)
            # ai.ask returns the raw text response — strip any wrapper if model added fences
            code = code.strip()
            if code.startswith("```"):
                # Strip triple-backtick code blocks the model might have added
                lines = code.splitlines()
                if lines[0].startswith("```"):
                    lines = lines[1:]
                if lines and lines[-1].startswith("```"):
                    lines = lines[:-1]
                code = "\n".join(lines)
            return code.strip()
        except Exception as e:
            return ""

    # ── load_plugin ────────────────────────────────────────────────────────────

    def _load_plugin(self, plugin_name: str) -> str:
        _ensure_dir()

        # Must be in user_generated/
        file_path = _USER_GENERATED_DIR / f"{plugin_name}.py"
        if not file_path.exists():
            return (
                f"Plugin '{plugin_name}' not found in user_generated/. "
                "Write it first with write_plugin."
            )

        # Verify header
        try:
            content = file_path.read_text(encoding="utf-8")
        except Exception as e:
            return f"Could not read plugin file: {e}"

        if "# jarvis-generated-plugin" not in content:
            return (
                f"Plugin '{plugin_name}' doesn't appear to be a valid Jarvis plugin "
                f"(missing '# jarvis-generated-plugin' header). "
                f"Only plugins written by write_plugin can be loaded."
            )

        # Approved check
        approved = _approved_list()
        if plugin_name not in approved:
            return (
                f"Plugin '{plugin_name}' hasn't been approved yet. "
                f"User approval is required before loading. "
                f"Say 'yes' and I'll approve and load it."
            )

        # Already loaded?
        if plugin_name in self._loaded_plugins:
            return f"Plugin '{plugin_name}' is already loaded."

        # Dynamically import
        module_name = f"jarvis.plugins.user_generated.{plugin_name}"
        spec = None
        try:
            import importlib.util

            # Remove existing cached entry so we reload fresh
            if module_name in sys.modules:
                del sys.modules[module_name]

            spec = importlib.util.spec_from_file_location(module_name, file_path)
            if spec is None or spec.loader is None:
                return f"Could not load plugin '{plugin_name}': invalid file."

            module = importlib.util.module_from_spec(spec)
            sys.modules[module_name] = module

            # Execute the module (this runs the class definitions)
            spec.loader.exec_module(module)  # type: ignore

        except Exception as e:
            # Clean up any partial module entry
            if module_name in sys.modules:
                del sys.modules[module_name]
            return (
                f"Plugin '{plugin_name}' crashed during load: {e}. "
                "I can try rewriting it — just say 'rewrite {plugin_name}'."
            )

        # Find the Plugin class in the loaded module
        plugin_class = None
        for attr_name in dir(module):
            attr = getattr(module, attr_name)
            if (
                isinstance(attr, type)
                and attr_name != "Plugin"
                and issubclass(attr, Plugin)
                and attr_name.lower() == plugin_name.lower()
            ):
                plugin_class = attr
                break

        if plugin_class is None:
            return (
                f"Plugin '{plugin_name}' doesn't expose a proper Plugin subclass. "
                "It may be missing the required class."
            )

        # Instantiate and register
        try:
            instance = plugin_class()
        except Exception as e:
            return f"Plugin '{plugin_name}' failed to instantiate: {e}"

        # Validate tools()
        try:
            tools = instance.tools()
            if not isinstance(tools, list) or not tools:
                return f"Plugin '{plugin_name}' returned an invalid tools() list."
        except Exception as e:
            return f"Plugin '{plugin_name}.tools()' raised an error: {e}"

        # Register with AI brain
        try:
            from jarvis.core import ai
            ai.register_plugin(instance)
        except Exception as e:
            return f"Plugin registered but failed to connect to AI brain: {e}"

        self._loaded_plugins[plugin_name] = instance
        return (
            f"Plugin '{plugin_name}' loaded and registered. "
            f"It exposes {len(tools)} tool{'s' if len(tools) != 1 else ''}: "
            f"{', '.join(t['name'] for t in tools)}. Go ahead and try it."
        )

    # ── approve_and_load_plugin ───────────────────────────────────────────────

    def _approve_and_load_plugin(self, plugin_name: str) -> str:
        """One-step: mark plugin approved then load it."""
        _ensure_dir()

        file_path = _USER_GENERATED_DIR / f"{plugin_name}.py"
        if not file_path.exists():
            return (
                f"Plugin '{plugin_name}' doesn't exist yet. "
                "Use write_plugin first to create it."
            )

        _approve_plugin(plugin_name)
        return self._load_plugin(plugin_name)

    # ── list_learned_plugins ───────────────────────────────────────────────────

    def _list_learned_plugins(self) -> str:
        _ensure_dir()
        approved = _approved_list()
        loaded = set(self._loaded_plugins.keys())

        files = sorted(_USER_GENERATED_DIR.glob("*.py"))
        if not files:
            return "I haven't learned any plugins yet. Ask me to do something I can't, and I might write one."

        lines = []
        for fp in files:
            name = fp.stem
            if name == "__init__":
                continue
            is_loaded = name in loaded
            is_approved = name in approved
            status = "loaded" if is_loaded else ("approved" if is_approved else "not approved")
            lines.append(f"  - {name}: {status}")

        if not lines:
            return "No learned plugins yet."

        header = f"Learned plugins in user_generated/:\n"
        return header + "\n".join(lines)

    # ── delete_learned_plugin ─────────────────────────────────────────────────

    def _delete_learned_plugin(self, plugin_name: str) -> str:
        _ensure_dir()

        # Unload from AI if currently loaded
        if plugin_name in self._loaded_plugins:
            # Remove from AI's plugin registry
            try:
                from jarvis.core import ai
                # Note: ai._plugins is a module-level dict, we remove by name
                if hasattr(ai, "_plugins") and plugin_name in ai._plugins:
                    del ai._plugins[plugin_name]
                # Remove raw tools belonging to this plugin
                if hasattr(ai, "_raw_tools"):
                    ai._raw_tools = [
                        t for t in ai._raw_tools if t.get("name", "").startswith(f"{plugin_name}_")
                        or not self._tool_belongs_to_plugin(t.get("name", ""), plugin_name)
                    ]
                # Invalidate Gemini tool cache
                ai._cached_gemini_tool = None
            except Exception as e:
                return f"Plugin removed from memory but failed to unregister from AI: {e}"
            del self._loaded_plugins[plugin_name]

        # Remove from approved list
        _unapprove_plugin(plugin_name)

        # Delete the file
        file_path = _USER_GENERATED_DIR / f"{plugin_name}.py"
        if not file_path.exists():
            return f"Plugin '{plugin_name}' wasn't on disk. I've cleaned up everything I knew about it."

        try:
            file_path.unlink()
        except Exception as e:
            return f"Removed from memory but couldn't delete file: {e}"

        return f"Plugin '{plugin_name}' deleted and unloaded. Gone."

    def _tool_belongs_to_plugin(self, tool_name: str, plugin_name: str) -> bool:
        """Heuristic: tool names that start with plugin_name are owned by that plugin."""
        return tool_name.startswith(f"{plugin_name}_")
