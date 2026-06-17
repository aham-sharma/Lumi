"""
jarvis/plugins/utilities.py - Swiss-army-knife utilities.

Tools: calculate, generate_password, encode_decode, get_ip_info,
       ping_host, read_pdf, zip_folder, unzip_archive.
"""
from __future__ import annotations

import ast
import base64
import logging
import math
import operator
import os
import platform
import re
import secrets
import string
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.utilities")

_PLATFORM = platform.system()

# ── Safe math evaluator ───────────────────────────────────────────────────────
_SAFE_NODES = (
    ast.Expression, ast.BinOp, ast.UnaryOp, ast.Num, ast.Constant,
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.Mod, ast.FloorDiv,
    ast.USub, ast.UAdd,
    ast.Call, ast.Name, ast.Load,
)
_SAFE_NAMES = {
    "abs": abs, "round": round, "min": min, "max": max,
    "sum": sum, "pow": pow, "sqrt": math.sqrt, "pi": math.pi,
    "e": math.e, "log": math.log, "log10": math.log10, "log2": math.log2,
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "floor": math.floor, "ceil": math.ceil, "factorial": math.factorial,
    "hex": hex, "oct": oct, "bin": bin, "int": int, "float": float,
}


def _safe_eval(expr: str) -> Any:
    tree = ast.parse(expr.strip(), mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, _SAFE_NODES):
            if isinstance(node, ast.Name) and node.id in _SAFE_NAMES:
                continue
            if isinstance(node, (ast.Name, ast.Load)):
                continue
            raise ValueError(f"Disallowed expression: {type(node).__name__}")
    return eval(compile(tree, "<expr>", "eval"), {"__builtins__": {}}, _SAFE_NAMES)


class UtilitiesPlugin(Plugin):
    name = "utilities"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "calculate",
                "description": (
                    "Evaluate a math expression and return the result. "
                    "Supports: +, -, *, /, **, %, sqrt, sin, cos, tan, log, "
                    "pi, e, floor, ceil, factorial, abs, round, min, max, hex, bin. "
                    "Examples: '2**32', 'sqrt(144)', 'sin(pi/2)', '17 % 5'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "expression": {
                            "type": "string",
                            "description": "Math expression to evaluate",
                        },
                    },
                    "required": ["expression"],
                },
            },
            {
                "name": "generate_password",
                "description": (
                    "Generate a cryptographically secure random password. "
                    "Use when the user asks to create a password or passphrase."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "length": {
                            "type": "integer",
                            "description": "Password length (default 16, max 128)",
                            "default": 16,
                        },
                        "include_symbols": {
                            "type": "boolean",
                            "description": "Include special characters like !@#$%",
                            "default": True,
                        },
                        "include_numbers": {
                            "type": "boolean",
                            "default": True,
                        },
                        "passphrase": {
                            "type": "boolean",
                            "description": "Generate a word-based passphrase instead of random chars",
                            "default": False,
                        },
                    },
                },
            },
            {
                "name": "encode_decode",
                "description": (
                    "Encode or decode text. Supported formats: "
                    "base64, base64_decode, url_encode, url_decode, "
                    "hex_encode, hex_decode, reverse, rot13."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "The text to process"},
                        "operation": {
                            "type": "string",
                            "enum": [
                                "base64", "base64_decode",
                                "url_encode", "url_decode",
                                "hex_encode", "hex_decode",
                                "reverse", "rot13",
                            ],
                        },
                    },
                    "required": ["text", "operation"],
                },
            },
            {
                "name": "get_my_ip",
                "description": (
                    "Get the current public IP address, local IP, and network information. "
                    "Use when user asks 'what is my IP', 'what network am I on'."
                ),
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "check_ping",
                "description": (
                    "Ping a hostname or IP address to check connectivity and latency. "
                    "Returns round-trip time or indicates unreachable."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "host": {
                            "type": "string",
                            "description": "Hostname or IP address to ping, e.g. 'google.com' or '8.8.8.8'",
                        },
                        "count": {
                            "type": "integer",
                            "description": "Number of pings (default 4, max 10)",
                            "default": 4,
                        },
                    },
                    "required": ["host"],
                },
            },
            {
                "name": "quick_read_pdf",
                "description": (
                    "Read and extract text content from a PDF file. "
                    "Use when user says 'read this PDF', 'what does this PDF say', "
                    "or 'summarize this document'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Full path to the PDF file",
                        },
                        "max_pages": {
                            "type": "integer",
                            "description": "Maximum pages to read (default 10)",
                            "default": 10,
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "zip_files",
                "description": "Create a zip archive from a file or folder.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "source": {
                            "type": "string",
                            "description": "Path to file or folder to zip",
                        },
                        "output": {
                            "type": "string",
                            "description": "Output zip file path (optional; defaults to source.zip)",
                        },
                    },
                    "required": ["source"],
                },
            },
            {
                "name": "unzip_archive",
                "description": "Extract a zip archive to a folder.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "archive": {
                            "type": "string",
                            "description": "Path to the zip file",
                        },
                        "destination": {
                            "type": "string",
                            "description": "Folder to extract into (optional; defaults to same directory)",
                        },
                    },
                    "required": ["archive"],
                },
            },
            {
                "name": "convert_units",
                "description": (
                    "Convert between units of measurement. "
                    "Supports: length, weight/mass, temperature, speed, area, volume, time, data."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "value": {"type": "number", "description": "The value to convert"},
                        "from_unit": {"type": "string", "description": "Source unit, e.g. 'km', 'kg', 'celsius', 'mph'"},
                        "to_unit": {"type": "string", "description": "Target unit, e.g. 'miles', 'lbs', 'fahrenheit', 'kph'"},
                    },
                    "required": ["value", "from_unit", "to_unit"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "calculate":
                return self._calculate(args["expression"])
            case "generate_password":
                return self._generate_password(
                    int(args.get("length", 16)),
                    bool(args.get("include_symbols", True)),
                    bool(args.get("include_numbers", True)),
                    bool(args.get("passphrase", False)),
                )
            case "encode_decode":
                return self._encode_decode(args["text"], args["operation"])
            case "get_my_ip":
                return self._get_ip_info()
            case "check_ping":
                return self._ping(args["host"], min(int(args.get("count", 4)), 10))
            case "quick_read_pdf":
                return self._read_pdf(args["path"], int(args.get("max_pages", 10)))
            case "zip_files":
                return self._zip(args["source"], args.get("output"))
            case "unzip_archive":
                return self._unzip(args["archive"], args.get("destination"))
            case "convert_units":
                return self._convert_units(args["value"], args["from_unit"], args["to_unit"])
        return f"Unknown utility: {tool_name}"

    # ── Calculate ─────────────────────────────────────────────────────────────

    def _calculate(self, expr: str) -> str:
        try:
            # Clean up common notation differences
            expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/")
            result = _safe_eval(expr)
            if isinstance(result, float):
                if result == int(result) and abs(result) < 1e15:
                    return f"{expr} = {int(result)}"
                return f"{expr} = {result:.10g}"
            return f"{expr} = {result}"
        except ZeroDivisionError:
            return "Error: division by zero."
        except Exception as e:
            return f"Could not evaluate '{expr}': {e}"

    # ── Password ──────────────────────────────────────────────────────────────

    def _generate_password(
        self, length: int, symbols: bool, numbers: bool, passphrase: bool
    ) -> str:
        length = max(4, min(length, 128))

        if passphrase:
            words = [
                "apple", "bridge", "castle", "dragon", "eagle", "forest",
                "galaxy", "harbor", "island", "jungle", "knight", "lantern",
                "marble", "nebula", "orchid", "palace", "quartz", "river",
                "shadow", "throne", "umbrella", "valley", "winter", "xylophone",
                "yellow", "zenith", "amber", "blaze", "crystal", "dawn",
            ]
            chosen = [secrets.choice(words) for _ in range(4)]
            num = secrets.randbelow(9999)
            pwd = "-".join(chosen) + f"-{num}"
            return f"Passphrase: {pwd}"

        charset = string.ascii_letters
        if numbers:
            charset += string.digits
        if symbols:
            charset += "!@#$%^&*()_+-=[]{}|;:,.<>?"

        pwd = "".join(secrets.choice(charset) for _ in range(length))
        # Copy to clipboard silently
        try:
            import pyperclip
            pyperclip.copy(pwd)
            clipboard_note = " (copied to clipboard)"
        except Exception:
            clipboard_note = ""
        return f"Password: {pwd}{clipboard_note}"

    # ── Encode/decode ─────────────────────────────────────────────────────────

    def _encode_decode(self, text: str, operation: str) -> str:
        try:
            match operation:
                case "base64":
                    return base64.b64encode(text.encode()).decode()
                case "base64_decode":
                    return base64.b64decode(text.encode()).decode(errors="replace")
                case "url_encode":
                    return urllib.parse.quote(text)
                case "url_decode":
                    return urllib.parse.unquote(text)
                case "hex_encode":
                    return text.encode().hex()
                case "hex_decode":
                    return bytes.fromhex(text.replace(" ", "")).decode(errors="replace")
                case "reverse":
                    return text[::-1]
                case "rot13":
                    return text.translate(
                        str.maketrans(
                            "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
                            "NOPQRSTUVWXYZABCDEFGHIJKLMnopqrstuvwxyzabcdefghijklm",
                        )
                    )
            return f"Unknown operation: {operation}"
        except Exception as e:
            return f"{operation} failed: {e}"

    # ── IP info ───────────────────────────────────────────────────────────────

    def _get_ip_info(self) -> str:
        parts = []

        # Local IP
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            s.close()
            parts.append(f"Local IP: {local_ip}")
        except Exception:
            pass

        # Public IP
        try:
            req = urllib.request.Request(
                "https://api.ipify.org", headers={"User-Agent": "jarvis/1.0"}
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                public_ip = resp.read().decode().strip()
            parts.append(f"Public IP: {public_ip}")
        except Exception:
            parts.append("Public IP: unavailable")

        # Hostname
        try:
            import socket
            parts.append(f"Hostname: {socket.gethostname()}")
        except Exception:
            pass

        return " | ".join(parts) if parts else "Could not retrieve IP information."

    # ── Ping ──────────────────────────────────────────────────────────────────

    def _ping(self, host: str, count: int) -> str:
        # Validate host to prevent injection
        if not re.match(r'^[\w\.\-]+$', host):
            return f"Invalid hostname: '{host}'"
        try:
            if _PLATFORM == "Windows":
                cmd = ["ping", "-n", str(count), host]
            else:
                cmd = ["ping", "-c", str(count), host]
            proc = subprocess.run(
                cmd, capture_output=True, text=True, timeout=30
            )
            output = proc.stdout.strip()
            # Extract key summary line
            lines = output.split("\n")
            summary = [l for l in lines if any(
                k in l.lower() for k in ["average", "avg", "packets", "transmitted", "loss"]
            )]
            if summary:
                return f"Ping {host}:\n" + "\n".join(summary[-3:])
            return f"Ping {host}:\n{output[-300:]}"
        except subprocess.TimeoutExpired:
            return f"Ping timed out: {host}"
        except Exception as e:
            return f"Ping failed: {e}"

    # ── PDF reader ────────────────────────────────────────────────────────────

    def _read_pdf(self, path: str, max_pages: int) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"PDF not found: {path}"
        if p.suffix.lower() != ".pdf":
            return f"Not a PDF file: {path}"

        # Try PyMuPDF (fitz) first, then pypdf, then pdfplumber
        for reader_fn in [self._read_pdf_fitz, self._read_pdf_pypdf]:
            result = reader_fn(p, max_pages)
            if result and not result.startswith("not installed"):
                return result

        return (
            "Could not read PDF. Install a reader: pip install pymupdf or pip install pypdf"
        )

    def _read_pdf_fitz(self, p: Path, max_pages: int) -> str:
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(str(p))
            pages = min(max_pages, len(doc))
            text = ""
            for i in range(pages):
                text += doc[i].get_text()
            doc.close()
            text = text.strip()
            if not text:
                return f"PDF has {pages} page(s) but no extractable text (may be scanned/image-based)."
            if len(text) > 3000:
                text = text[:3000] + f"\n… ({len(text)} chars total, showing first 3000)"
            return f"PDF content ({pages} page(s)):\n{text}"
        except ImportError:
            return "not installed"
        except Exception as e:
            return f"PDF read error: {e}"

    def _read_pdf_pypdf(self, p: Path, max_pages: int) -> str:
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(p))
            pages = min(max_pages, len(reader.pages))
            text = "\n".join(
                reader.pages[i].extract_text() or "" for i in range(pages)
            ).strip()
            if not text:
                return f"PDF has {pages} page(s) but no extractable text."
            if len(text) > 3000:
                text = text[:3000] + f"\n… ({len(text)} chars total)"
            return f"PDF content ({pages} page(s)):\n{text}"
        except ImportError:
            return "not installed"
        except Exception as e:
            return f"PDF read error: {e}"

    # ── Zip / Unzip ───────────────────────────────────────────────────────────

    def _zip(self, source: str, output: str | None) -> str:
        import zipfile
        src = Path(source).expanduser()
        if not src.exists():
            return f"Source not found: {source}"
        out = Path(output).expanduser() if output else src.with_suffix(".zip")
        try:
            if src.is_file():
                with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.write(src, src.name)
            else:
                with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
                    for f in src.rglob("*"):
                        if f.is_file():
                            zf.write(f, f.relative_to(src.parent))
            return f"Zipped to: {out}"
        except Exception as e:
            return f"Zip failed: {e}"

    def _unzip(self, archive: str, destination: str | None) -> str:
        import zipfile
        arc = Path(archive).expanduser()
        if not arc.exists():
            return f"Archive not found: {archive}"
        dest = Path(destination).expanduser() if destination else arc.parent / arc.stem
        try:
            with zipfile.ZipFile(arc, "r") as zf:
                zf.extractall(dest)
            return f"Extracted to: {dest}"
        except Exception as e:
            return f"Unzip failed: {e}"

    # ── Unit conversion ────────────────────────────────────────────────────────

    # Conversion table to SI base units
    _UNITS: dict[str, tuple[str, float]] = {
        # Length → meters
        "m": ("length", 1), "meter": ("length", 1), "meters": ("length", 1),
        "km": ("length", 1000), "kilometer": ("length", 1000), "kilometers": ("length", 1000),
        "cm": ("length", 0.01), "mm": ("length", 0.001),
        "mile": ("length", 1609.344), "miles": ("length", 1609.344),
        "yard": ("length", 0.9144), "yards": ("length", 0.9144),
        "foot": ("length", 0.3048), "feet": ("length", 0.3048), "ft": ("length", 0.3048),
        "inch": ("length", 0.0254), "inches": ("length", 0.0254), "in": ("length", 0.0254),
        "nm": ("length", 1e-9),
        # Mass → kg
        "kg": ("mass", 1), "kilogram": ("mass", 1), "kilograms": ("mass", 1),
        "g": ("mass", 0.001), "gram": ("mass", 0.001), "grams": ("mass", 0.001),
        "mg": ("mass", 1e-6), "lb": ("mass", 0.453592), "lbs": ("mass", 0.453592),
        "pound": ("mass", 0.453592), "pounds": ("mass", 0.453592),
        "oz": ("mass", 0.0283495), "ounce": ("mass", 0.0283495), "ounces": ("mass", 0.0283495),
        "ton": ("mass", 1000), "tonne": ("mass", 1000),
        # Speed → m/s
        "mps": ("speed", 1), "m/s": ("speed", 1),
        "kph": ("speed", 1/3.6), "km/h": ("speed", 1/3.6), "kmh": ("speed", 1/3.6),
        "mph": ("speed", 0.44704), "mi/h": ("speed", 0.44704),
        "knot": ("speed", 0.514444), "knots": ("speed", 0.514444),
        # Data → bytes
        "b": ("data", 1), "byte": ("data", 1), "bytes": ("data", 1),
        "kb": ("data", 1024), "kilobyte": ("data", 1024), "kilobytes": ("data", 1024),
        "mb": ("data", 1024**2), "megabyte": ("data", 1024**2), "megabytes": ("data", 1024**2),
        "gb": ("data", 1024**3), "gigabyte": ("data", 1024**3), "gigabytes": ("data", 1024**3),
        "tb": ("data", 1024**4), "terabyte": ("data", 1024**4), "terabytes": ("data", 1024**4),
        # Time → seconds
        "s": ("time", 1), "sec": ("time", 1), "second": ("time", 1), "seconds": ("time", 1),
        "min": ("time", 60), "minute": ("time", 60), "minutes": ("time", 60),
        "hour": ("time", 3600), "hours": ("time", 3600), "hr": ("time", 3600),
        "day": ("time", 86400), "days": ("time", 86400),
        "week": ("time", 604800), "weeks": ("time", 604800),
        "month": ("time", 2592000), "months": ("time", 2592000),
        "year": ("time", 31536000), "years": ("time", 31536000),
    }

    def _convert_units(self, value: float, from_unit: str, to_unit: str) -> str:
        fu = from_unit.lower().strip()
        tu = to_unit.lower().strip()

        # Temperature is special (not multiplicative)
        temp_units = {"celsius", "c", "fahrenheit", "f", "kelvin", "k"}
        if fu in temp_units or tu in temp_units:
            return self._convert_temp(value, fu, tu)

        if fu not in self._UNITS:
            return f"Unknown unit: '{from_unit}'. Try: km, miles, kg, lbs, mph, kph, GB, MB, hours, etc."
        if tu not in self._UNITS:
            return f"Unknown unit: '{to_unit}'. Try: km, miles, kg, lbs, mph, kph, GB, MB, hours, etc."

        from_cat, from_factor = self._UNITS[fu]
        to_cat, to_factor = self._UNITS[tu]

        if from_cat != to_cat:
            return f"Cannot convert {from_cat} to {to_cat}."

        si_value = value * from_factor
        result = si_value / to_factor

        if result == int(result) and abs(result) < 1e12:
            return f"{value} {from_unit} = {int(result)} {to_unit}"
        return f"{value} {from_unit} = {result:.6g} {to_unit}"

    def _convert_temp(self, value: float, from_u: str, to_u: str) -> str:
        # Normalize names
        aliases = {"celsius": "c", "fahrenheit": "f", "kelvin": "k"}
        fu = aliases.get(from_u, from_u)
        tu = aliases.get(to_u, to_u)

        try:
            if fu == tu:
                return f"{value} = {value}"
            elif fu == "c" and tu == "f":
                r = value * 9/5 + 32
            elif fu == "f" and tu == "c":
                r = (value - 32) * 5/9
            elif fu == "c" and tu == "k":
                r = value + 273.15
            elif fu == "k" and tu == "c":
                r = value - 273.15
            elif fu == "f" and tu == "k":
                r = (value - 32) * 5/9 + 273.15
            elif fu == "k" and tu == "f":
                r = (value - 273.15) * 9/5 + 32
            else:
                return f"Unknown temperature units: {from_u} → {to_u}"
            return f"{value}° = {r:.2f}°"
        except Exception as e:
            return f"Conversion error: {e}"
