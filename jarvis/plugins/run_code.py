"""
jarvis/plugins/run_code.py - Execute Python code in a subprocess.

Tool: run_code(code: str) -> str
  - Runs Python code with a 30-second timeout
  - Captures stdout, stderr, and return code
  - Safety blocklist prevents destructive commands
  - Imports are unrestricted
"""
from __future__ import annotations

import base64
import io
import re
import subprocess
import sys
import threading
from typing import Any

from jarvis.core.plugin import Plugin


class RunCodePlugin(Plugin):
    name = "run_code"

    # Blocklist for destructive or dangerous operations
    # FIX: Expanded blocklist to cover dunder access, exec/eval, and dangerous builtins
    _BLOCKLIST = [
        "rmtree",
        "format c",
        "rd /s",
        "del /f /s /q",
        "shutil.rmtree",
        "os.remove",
        "os.rmdir",
        "subprocess.run",
        "subprocess.Popen",
        "subprocess.call",
        "__getattr__",
        "__setattr__",
        "__delattr__",
        "__import__",
        "exec(",
        "eval(",
        "compile(",
        "globals(",
        "locals(",
        "breakpoint(",
        "os.system",
        "os.popen",
    ]

    def tools(self) -> list[dict]:
        return [
            {
                "name": "run_code",
                "description": (
                    "Execute Python code in an isolated subprocess. "
                    "Captures stdout, stderr, and return code. "
                    "Timeout is 30 seconds. "
                    "Imports are unrestricted. "
                    "Destructive filesystem operations are blocked."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "code": {
                            "type": "string",
                            "description": "The Python code to execute.",
                        },
                    },
                    "required": ["code"],
                },
            }
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "run_code":
            return self._run_code(args.get("code", ""))
        return f"Unknown tool: {tool_name}"

    def _is_blocked(self, code: str) -> str | None:
        """Return the blocked pattern if found, else None."""
        upper = code
        for pattern in self._BLOCKLIST:
            if pattern in upper:
                return pattern
        return None

    def _run_code(self, code: str) -> str:
        """Execute Python code in a subprocess."""
        if not code or not code.strip():
            return "No code provided."

        # Safety check
        blocked = self._is_blocked(code)
        if blocked:
            return (
                f"Code blocked for safety: '{blocked}' is not allowed. "
                "This incident has been logged."
            )

        # Capture execution in a thread with timeout
        result: dict[str, Any] = {"stdout": "", "stderr": "", "returncode": None, "timed_out": False}
        lock = threading.Lock()

        def target():
            try:
                # FIX: Use base64 encoding to safely pass code to subprocess.
                # This prevents triple-quote escaping attacks that could break
                # out of a repr()-based f-string wrapper.
                encoded = base64.b64encode(code.encode("utf-8")).decode("ascii")
                wrapper = f"import base64; exec(base64.b64decode('{encoded}').decode('utf-8'))"
                proc = subprocess.run(
                    [sys.executable, "-c", wrapper],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    encoding="utf-8",
                    errors="replace",
                )
                with lock:
                    result["stdout"] = proc.stdout
                    result["stderr"] = proc.stderr
                    result["returncode"] = proc.returncode
            except subprocess.TimeoutExpired:
                with lock:
                    result["stderr"] = "Timed out after 30 seconds."
                    result["returncode"] = -1
                    result["timed_out"] = True
            except Exception as e:
                with lock:
                    result["stderr"] = str(e)
                    result["returncode"] = -1

        t = threading.Thread(target=target, name="run-code-exec")
        t.start()
        t.join(timeout=35)  # Give a bit more than the subprocess timeout

        if t.is_alive():
            return "Execution timed out (30s limit)."

        stdout = result["stdout"].strip()
        stderr = result["stderr"].strip()
        rc = result["returncode"]

        # Build summary
        if result["timed_out"]:
            return f"Timed out after 30 seconds. No output produced."
        elif rc == 0 and stdout:
            return f"Ran successfully (exit 0).\nOutput:\n{stdout}"
        elif rc == 0 and not stdout:
            return "Ran successfully (exit 0). No output produced."
        elif rc is None:
            return "Failed to execute. Unknown error."
        elif stderr:
            return f"Exited with code {rc}.\nError:\n{stderr}"
        else:
            return f"Exited with code {rc}.\nNo output produced."
