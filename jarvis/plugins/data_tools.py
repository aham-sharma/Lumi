"""
jarvis/plugins/data_tools.py - Extract structured data from text + bulk file operations.

The "glue" plugin: when Jarvis reads raw text from WhatsApp/email/web,
these tools extract phone numbers, prices, names, dates, emails, tables, etc.
and bulk-operate on files (rename, organize, count, find duplicates).

Tools: extract_data, bulk_rename, organize_folder, find_duplicates,
       list_directory, text_stats, convert_json_csv, merge_text_files
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.data_tools")


class DataToolsPlugin(Plugin):
    name = "data_tools"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "extract_data",
                "description": (
                    "Extract structured data from raw text — phone numbers, emails, prices, "
                    "dates, URLs, names, addresses, or any custom pattern. "
                    "Use AFTER reading a WhatsApp chat, email, document, or webpage to pull out "
                    "the specific information you need before saving to a spreadsheet or report. "
                    "Example: extract all phone numbers and names from a group chat."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {
                            "type": "string",
                            "description": "The raw text to extract data from",
                        },
                        "extract": {
                            "type": "array",
                            "items": {
                                "type": "string",
                                "enum": [
                                    "phone_numbers", "emails", "prices", "dates",
                                    "urls", "hashtags", "mentions", "numbers",
                                    "addresses", "times",
                                ],
                            },
                            "description": "What types of data to extract",
                        },
                    },
                    "required": ["text", "extract"],
                },
            },
            {
                "name": "bulk_rename",
                "description": (
                    "Rename multiple files in a folder at once. "
                    "Use for: adding prefixes/suffixes, numbering files, replacing text in names, "
                    "changing extensions, cleaning up messy filenames."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "folder": {
                            "type": "string",
                            "description": "Folder containing files to rename",
                        },
                        "pattern": {
                            "type": "string",
                            "description": "Filter files by pattern, e.g. '*.jpg' or '*.txt' (default: all files)",
                            "default": "*",
                        },
                        "add_prefix": {"type": "string", "description": "Add this text before each filename"},
                        "add_suffix": {"type": "string", "description": "Add this text before the extension"},
                        "replace_text": {"type": "string", "description": "Text to find and replace in filenames"},
                        "replace_with": {"type": "string", "description": "Replacement text (use with replace_text)"},
                        "add_numbers": {
                            "type": "boolean",
                            "description": "Number files sequentially: 001_file.jpg, 002_file.jpg",
                            "default": False,
                        },
                        "dry_run": {
                            "type": "boolean",
                            "description": "Preview changes without actually renaming (default: false)",
                            "default": False,
                        },
                    },
                    "required": ["folder"],
                },
            },
            {
                "name": "organize_folder",
                "description": (
                    "Automatically sort files in a folder into subfolders by type. "
                    "Images → Images/, Documents → Documents/, Videos → Videos/, etc. "
                    "Great for cleaning up Downloads or Desktop folders."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "folder": {
                            "type": "string",
                            "description": "Folder to organize",
                        },
                        "dry_run": {
                            "type": "boolean",
                            "description": "Preview what would happen without moving files",
                            "default": False,
                        },
                    },
                    "required": ["folder"],
                },
            },
            {
                "name": "list_directory",
                "description": (
                    "List files and folders in a directory with sizes, dates, and types. "
                    "Use to see what's in a folder before operating on it."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Directory path (default: Desktop)",
                        },
                        "show_hidden": {"type": "boolean", "default": False},
                        "filter_ext": {
                            "type": "string",
                            "description": "Only show files with this extension, e.g. '.pdf'",
                        },
                        "sort_by": {
                            "type": "string",
                            "enum": ["name", "size", "date", "type"],
                            "default": "name",
                        },
                    },
                },
            },
            {
                "name": "find_duplicates",
                "description": "Find duplicate files in a folder by comparing file content (not just names).",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "folder": {"type": "string", "description": "Folder to scan for duplicates"},
                        "delete_duplicates": {
                            "type": "boolean",
                            "description": "Automatically delete duplicate files (keeps one copy). Default: false (just report).",
                            "default": False,
                        },
                    },
                    "required": ["folder"],
                },
            },
            {
                "name": "text_stats",
                "description": (
                    "Get word count, character count, sentence count, and reading time for text or a file. "
                    "Also extracts the most common words."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to analyze (provide this or path)"},
                        "path": {"type": "string", "description": "File path to analyze (alternative to text)"},
                    },
                },
            },
            {
                "name": "convert_json_csv",
                "description": "Convert a JSON file to CSV or a CSV file to JSON.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the JSON or CSV file"},
                        "output": {"type": "string", "description": "Output path (default: same folder with new extension)"},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "merge_text_files",
                "description": "Merge multiple text files into one, with optional separators between them.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "files": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of file paths to merge in order",
                        },
                        "folder": {
                            "type": "string",
                            "description": "Alternative: merge all .txt files in this folder",
                        },
                        "output": {"type": "string", "description": "Output path (default: Desktop/merged.txt)"},
                        "separator": {
                            "type": "string",
                            "description": "Text to insert between files (default: '\\n---\\n')",
                            "default": "\n---\n",
                        },
                    },
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "extract_data":
                return self._extract_data(args["text"], args["extract"])
            case "bulk_rename":
                return self._bulk_rename(
                    args["folder"],
                    args.get("pattern", "*"),
                    args.get("add_prefix", ""),
                    args.get("add_suffix", ""),
                    args.get("replace_text", ""),
                    args.get("replace_with", ""),
                    bool(args.get("add_numbers", False)),
                    bool(args.get("dry_run", False)),
                )
            case "organize_folder":
                return self._organize(args["folder"], bool(args.get("dry_run", False)))
            case "list_directory":
                return self._list_dir(
                    args.get("path", str(Path.home() / "Desktop")),
                    bool(args.get("show_hidden", False)),
                    args.get("filter_ext", ""),
                    args.get("sort_by", "name"),
                )
            case "find_duplicates":
                return self._find_duplicates(args["folder"], bool(args.get("delete_duplicates", False)))
            case "text_stats":
                return self._text_stats(args.get("text", ""), args.get("path", ""))
            case "convert_json_csv":
                return self._convert_json_csv(args["path"], args.get("output", ""))
            case "merge_text_files":
                return self._merge_text(
                    args.get("files", []),
                    args.get("folder", ""),
                    args.get("output", ""),
                    args.get("separator", "\n---\n"),
                )
        return f"Unknown data_tools tool: {tool_name}"

    # ── Extract data ──────────────────────────────────────────────────────────

    _PATTERNS = {
        "phone_numbers": r"(?:\+?\d{1,3}[\s\-]?)?(?:\(?\d{2,4}\)?[\s\-]?)?\d{3,4}[\s\-]?\d{3,4}(?:[\s\-]?\d{2,4})?",
        "emails":        r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
        "prices":        r"(?:₹|Rs\.?|INR|USD|\$|€|£|¥)\s?\d[\d,]*(?:\.\d{1,2})?|\d[\d,]*(?:\.\d{1,2})?\s*(?:₹|Rs\.?|INR|USD|\$|€|£|¥)",
        "urls":          r"https?://[^\s<>\"']+",
        "hashtags":      r"#\w+",
        "mentions":      r"@\w+",
        "numbers":       r"\b\d+(?:\.\d+)?\b",
        "times":         r"\b(?:1[0-2]|0?[1-9]):[0-5]\d\s*(?:AM|PM|am|pm)?\b|\b(?:2[0-3]|[01]?\d):[0-5]\d\b",
        "dates":         r"\b(?:\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4}|\d{4}[\/\-\.]\d{1,2}[\/\-\.]\d{1,2}|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4})\b",
        "addresses":     r"\d+\s+[\w\s]+(?:Street|St|Avenue|Ave|Road|Rd|Lane|Ln|Drive|Dr|Boulevard|Blvd|Court|Ct|Place|Pl|Way|Circle|Cir)\.?",
    }

    def _extract_data(self, text: str, extract_types: list[str]) -> str:
        results: dict[str, list[str]] = {}
        for dtype in extract_types:
            pattern = self._PATTERNS.get(dtype)
            if not pattern:
                results[dtype] = [f"Unknown type: {dtype}"]
                continue
            found = list(dict.fromkeys(re.findall(pattern, text)))  # unique, order-preserved
            results[dtype] = found

        if not any(results.values()):
            return "No data found matching the requested types."

        lines = []
        for dtype, found in results.items():
            if found:
                lines.append(f"{dtype.replace('_', ' ').title()} ({len(found)}): {', '.join(str(f) for f in found[:30])}")
            else:
                lines.append(f"{dtype.replace('_', ' ').title()}: none found")
        return "\n".join(lines)

    # ── Bulk rename ───────────────────────────────────────────────────────────

    def _bulk_rename(
        self, folder: str, pattern: str, add_prefix: str, add_suffix: str,
        replace_text: str, replace_with: str, add_numbers: bool, dry_run: bool
    ) -> str:
        p = Path(folder).expanduser()
        if not p.is_dir():
            return f"Folder not found: {folder}"

        files = sorted(f for f in p.glob(pattern) if f.is_file())
        if not files:
            return f"No files matching '{pattern}' in {p}"

        renames = []
        for i, f in enumerate(files, 1):
            stem = f.stem
            ext = f.suffix

            if replace_text:
                stem = stem.replace(replace_text, replace_with)
            if add_prefix:
                stem = add_prefix + stem
            if add_suffix:
                stem = stem + add_suffix
            if add_numbers:
                stem = f"{i:03d}_{stem}"

            new_name = stem + ext
            renames.append((f, f.parent / new_name))

        if dry_run:
            preview = "\n".join(f"{a.name} → {b.name}" for a, b in renames[:20])
            if len(renames) > 20:
                preview += f"\n… and {len(renames) - 20} more"
            return f"Preview (dry run, nothing changed):\n{preview}"

        count = 0
        for old, new in renames:
            try:
                if old != new:
                    old.rename(new)
                    count += 1
            except Exception as e:
                logger.warning("Rename failed %s → %s: %s", old.name, new.name, e)

        return f"Renamed {count}/{len(renames)} files in {p}."

    # ── Organize folder ───────────────────────────────────────────────────────

    _CATEGORIES = {
        "Images":     {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tiff", ".ico", ".svg", ".heic", ".raw"},
        "Videos":     {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".3gp"},
        "Audio":      {".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a", ".opus"},
        "Documents":  {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".md", ".rtf", ".odt", ".csv"},
        "Archives":   {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"},
        "Code":       {".py", ".js", ".ts", ".html", ".css", ".json", ".xml", ".yaml", ".yml", ".sh", ".bat", ".ps1", ".java", ".cpp", ".c", ".h"},
        "Executables":{".exe", ".msi", ".apk", ".dmg", ".deb", ".rpm"},
        "Data":       {".db", ".sqlite", ".sql", ".csv", ".parquet", ".npy", ".pkl"},
    }

    def _organize(self, folder: str, dry_run: bool) -> str:
        p = Path(folder).expanduser()
        if not p.is_dir():
            return f"Folder not found: {folder}"

        moves: list[tuple[Path, Path]] = []
        for f in p.iterdir():
            if not f.is_file():
                continue
            ext = f.suffix.lower()
            category = next((cat for cat, exts in self._CATEGORIES.items() if ext in exts), "Other")
            dest_dir = p / category
            dest = dest_dir / f.name
            if dest != f:
                moves.append((f, dest))

        if not moves:
            return f"Folder is already organized (or empty): {p}"

        if dry_run:
            preview = "\n".join(f"{f.name} → {d.parent.name}/" for f, d in moves[:25])
            if len(moves) > 25:
                preview += f"\n… and {len(moves) - 25} more"
            return f"Preview ({len(moves)} files to move):\n{preview}"

        moved = 0
        for src, dst in moves:
            try:
                dst.parent.mkdir(exist_ok=True)
                shutil.move(str(src), str(dst))
                moved += 1
            except Exception as e:
                logger.warning("Move failed %s: %s", src.name, e)

        return f"Organized {moved}/{len(moves)} files in {p}. Files sorted into category folders."

    # ── List directory ────────────────────────────────────────────────────────

    def _list_dir(self, path: str, show_hidden: bool, filter_ext: str, sort_by: str) -> str:
        from datetime import datetime
        p = Path(path).expanduser()
        if not p.exists():
            return f"Path not found: {path}"

        items = list(p.iterdir())
        if not show_hidden:
            items = [i for i in items if not i.name.startswith(".")]
        if filter_ext:
            items = [i for i in items if i.is_file() and i.suffix.lower() == filter_ext.lower()]

        def sort_key(i: Path):
            if sort_by == "size":
                return i.stat().st_size if i.is_file() else 0
            if sort_by == "date":
                return i.stat().st_mtime
            if sort_by == "type":
                return (0 if i.is_dir() else 1, i.suffix, i.name.lower())
            return i.name.lower()

        items.sort(key=sort_key)

        lines = []
        total_size = 0
        for item in items[:50]:
            stat = item.stat()
            if item.is_dir():
                lines.append(f"[DIR]  {item.name}/")
            else:
                size_kb = stat.st_size // 1024
                total_size += stat.st_size
                date = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")
                lines.append(f"[FILE] {item.name}  ({size_kb}KB, {date})")

        header = f"{p} — {len(items)} item(s)"
        if total_size:
            header += f", total {total_size // 1024}KB"
        if len(items) > 50:
            header += f" (showing first 50)"

        return header + "\n" + "\n".join(lines)

    # ── Find duplicates ───────────────────────────────────────────────────────

    def _find_duplicates(self, folder: str, delete: bool) -> str:
        import hashlib
        p = Path(folder).expanduser()
        if not p.is_dir():
            return f"Folder not found: {folder}"

        hashes: dict[str, list[Path]] = defaultdict(list)
        for f in p.rglob("*"):
            if f.is_file():
                try:
                    h = hashlib.md5(f.read_bytes()).hexdigest()
                    hashes[h].append(f)
                except Exception:
                    pass

        dupes = {h: files for h, files in hashes.items() if len(files) > 1}
        if not dupes:
            return f"No duplicate files found in {p}."

        total_dupes = sum(len(v) - 1 for v in dupes.values())
        wasted_kb = sum((len(v) - 1) * v[0].stat().st_size for v in dupes.values()) // 1024

        lines = [f"Found {len(dupes)} groups of duplicates ({total_dupes} extra copies, {wasted_kb}KB wasted):"]
        for files in list(dupes.values())[:10]:
            lines.append(f"  {files[0].name}: " + ", ".join(f.parent.name + "/" + f.name for f in files[1:]))

        if delete:
            deleted = 0
            for files in dupes.values():
                for dup in files[1:]:
                    try:
                        dup.unlink()
                        deleted += 1
                    except Exception:
                        pass
            lines.append(f"\nDeleted {deleted} duplicate files. Kept one copy of each.")
        else:
            lines.append("\nTip: set delete_duplicates=true to remove them automatically.")

        return "\n".join(lines)

    # ── Text stats ────────────────────────────────────────────────────────────

    def _text_stats(self, text: str, path: str) -> str:
        if path:
            p = Path(path).expanduser()
            if not p.exists():
                return f"File not found: {path}"
            text = p.read_text(encoding="utf-8", errors="replace")

        if not text.strip():
            return "No text provided."

        words = re.findall(r"\b\w+\b", text.lower())
        sentences = re.split(r"[.!?]+", text)
        sentences = [s for s in sentences if s.strip()]
        reading_mins = max(1, len(words) // 200)

        # Top words (excluding common stopwords)
        stopwords = {"the", "a", "an", "and", "or", "but", "in", "on", "at", "to",
                     "for", "of", "is", "it", "i", "you", "he", "she", "we", "they",
                     "this", "that", "was", "are", "be", "has", "have", "had", "with"}
        freq: dict[str, int] = defaultdict(int)
        for w in words:
            if w not in stopwords and len(w) > 2:
                freq[w] += 1
        top_words = sorted(freq.items(), key=lambda x: -x[1])[:10]

        return (
            f"Characters: {len(text):,} | Words: {len(words):,} | Sentences: {len(sentences):,} | "
            f"Reading time: ~{reading_mins} min\n"
            f"Top words: {', '.join(f'{w}({c})' for w, c in top_words)}"
        )

    # ── Convert JSON ↔ CSV ────────────────────────────────────────────────────

    def _convert_json_csv(self, path: str, output: str) -> str:
        import csv
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"

        if p.suffix.lower() == ".json":
            # JSON → CSV
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = [data]
            if not isinstance(data, list) or not data:
                return "JSON must be an array of objects."
            out = Path(output).expanduser() if output else p.with_suffix(".csv")
            keys = list(data[0].keys())
            with open(out, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=keys)
                writer.writeheader()
                writer.writerows(data)
            return f"JSON → CSV: {out} ({len(data)} rows)"

        elif p.suffix.lower() == ".csv":
            # CSV → JSON
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            out = Path(output).expanduser() if output else p.with_suffix(".json")
            out.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
            return f"CSV → JSON: {out} ({len(rows)} records)"
        else:
            return f"Unsupported file type: {p.suffix} (only .json and .csv)"

    # ── Merge text files ──────────────────────────────────────────────────────

    def _merge_text(self, files: list, folder: str, output: str, separator: str) -> str:
        paths: list[Path] = []
        if folder:
            d = Path(folder).expanduser()
            if not d.is_dir():
                return f"Folder not found: {folder}"
            paths = sorted(f for f in d.rglob("*.txt") if f.is_file())
        elif files:
            paths = [Path(f).expanduser() for f in files]

        if not paths:
            return "No files to merge."

        out = Path(output).expanduser() if output else Path.home() / "Desktop" / "merged.txt"
        out.parent.mkdir(parents=True, exist_ok=True)

        parts = []
        for p in paths:
            if not p.exists():
                parts.append(f"[FILE NOT FOUND: {p}]")
                continue
            try:
                parts.append(p.read_text(encoding="utf-8", errors="replace"))
            except Exception as e:
                parts.append(f"[ERROR reading {p.name}: {e}]")

        out.write_text(separator.join(parts), encoding="utf-8")
        return f"Merged {len(parts)} file(s) → {out} ({out.stat().st_size // 1024}KB)"
