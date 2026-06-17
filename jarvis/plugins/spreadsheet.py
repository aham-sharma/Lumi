"""
jarvis/plugins/spreadsheet.py - Create, read, and edit spreadsheets directly.

Bypasses the need to control Excel via mouse/keyboard — Jarvis writes the file
itself using openpyxl (.xlsx) with csv as a built-in fallback.

Tools:
  create_spreadsheet   - Create a new Excel/CSV file from data
  read_spreadsheet     - Read rows from an Excel/CSV file
  append_to_spreadsheet - Add rows to an existing spreadsheet
  create_chart_spreadsheet - Create a spreadsheet with a bar/line/pie chart
"""
from __future__ import annotations

import csv
import io
import logging
import os
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.spreadsheet")


def _desktop() -> Path:
    return Path.home() / "Desktop"


def _resolve_path(filename: str, directory: str) -> Path:
    base = Path(directory).expanduser() if directory else _desktop()
    base.mkdir(parents=True, exist_ok=True)
    return base / filename


class SpreadsheetPlugin(Plugin):
    name = "spreadsheet"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "create_spreadsheet",
                "description": (
                    "Create an Excel (.xlsx) or CSV (.csv) file directly from data. "
                    "Use this instead of opening Excel and typing — it's instant and reliable. "
                    "Perfect for: organizing WhatsApp/chat data, making reports, "
                    "exporting lists, summarizing information into a table. "
                    "Provide headers (column names) and rows (list of lists). "
                    "Automatically opens the file after saving."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {
                            "type": "string",
                            "description": "File name with extension, e.g. 'data.xlsx' or 'report.csv'",
                        },
                        "headers": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Column names for the first row, e.g. ['Name', 'Amount', 'Date']",
                        },
                        "rows": {
                            "type": "array",
                            "items": {
                                "type": "array",
                                "items": {},
                            },
                            "description": "Data rows — each row is a list of values matching the headers",
                        },
                        "sheet_name": {
                            "type": "string",
                            "description": "Sheet/tab name (Excel only, default: 'Sheet1')",
                            "default": "Sheet1",
                        },
                        "directory": {
                            "type": "string",
                            "description": "Save location (default: Desktop)",
                        },
                        "open_after": {
                            "type": "boolean",
                            "description": "Open the file after saving (default: true)",
                            "default": True,
                        },
                    },
                    "required": ["filename", "headers", "rows"],
                },
            },
            {
                "name": "read_spreadsheet",
                "description": (
                    "Read the contents of an Excel (.xlsx) or CSV (.csv) file. "
                    "Returns column headers and data rows."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Full path to the spreadsheet file",
                        },
                        "sheet_name": {
                            "type": "string",
                            "description": "Sheet name to read (Excel only, default: first sheet)",
                        },
                        "max_rows": {
                            "type": "integer",
                            "description": "Maximum rows to return (default: 50)",
                            "default": 50,
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "append_to_spreadsheet",
                "description": (
                    "Add new rows to an existing Excel or CSV spreadsheet without overwriting it."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Full path to the existing spreadsheet",
                        },
                        "rows": {
                            "type": "array",
                            "items": {"type": "array", "items": {}},
                            "description": "Rows to append, each as a list of values",
                        },
                        "sheet_name": {
                            "type": "string",
                            "description": "Sheet name (Excel only)",
                        },
                    },
                    "required": ["path", "rows"],
                },
            },
            {
                "name": "create_chart_spreadsheet",
                "description": (
                    "Create an Excel spreadsheet with data AND a chart (bar, line, or pie). "
                    "Great for visualizing sales data, statistics, comparisons, trends."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {
                            "type": "string",
                            "description": "File name, e.g. 'sales_chart.xlsx'",
                        },
                        "headers": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Column names",
                        },
                        "rows": {
                            "type": "array",
                            "items": {"type": "array", "items": {}},
                            "description": "Data rows",
                        },
                        "chart_type": {
                            "type": "string",
                            "enum": ["bar", "line", "pie"],
                            "description": "Type of chart to embed",
                            "default": "bar",
                        },
                        "chart_title": {
                            "type": "string",
                            "description": "Title for the chart",
                        },
                        "directory": {
                            "type": "string",
                            "description": "Save location (default: Desktop)",
                        },
                    },
                    "required": ["filename", "headers", "rows"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "create_spreadsheet":
                return self._create(
                    args["filename"],
                    args["headers"],
                    args["rows"],
                    args.get("sheet_name", "Sheet1"),
                    args.get("directory", ""),
                    bool(args.get("open_after", True)),
                )
            case "read_spreadsheet":
                return self._read(
                    args["path"],
                    args.get("sheet_name"),
                    int(args.get("max_rows", 50)),
                )
            case "append_to_spreadsheet":
                return self._append(
                    args["path"],
                    args["rows"],
                    args.get("sheet_name"),
                )
            case "create_chart_spreadsheet":
                return self._create_chart(
                    args["filename"],
                    args["headers"],
                    args["rows"],
                    args.get("chart_type", "bar"),
                    args.get("chart_title", "Chart"),
                    args.get("directory", ""),
                )
        return f"Unknown spreadsheet tool: {tool_name}"

    # ── Create ────────────────────────────────────────────────────────────────

    def _create(
        self,
        filename: str,
        headers: list,
        rows: list,
        sheet_name: str,
        directory: str,
        open_after: bool,
    ) -> str:
        path = _resolve_path(filename, directory)
        ext = path.suffix.lower()

        try:
            if ext == ".xlsx":
                result = self._write_xlsx(path, headers, rows, sheet_name)
            else:
                # CSV (or anything else)
                if ext != ".csv":
                    path = path.with_suffix(".csv")
                result = self._write_csv(path, headers, rows)

            if open_after:
                self._open(path)
                return f"{result} Opened it for you."
            return result
        except Exception as e:
            logger.error("create_spreadsheet error: %s", e)
            return f"Could not create spreadsheet: {e}"

    def _write_xlsx(self, path: Path, headers: list, rows: list, sheet_name: str) -> str:
        try:
            import openpyxl
            from openpyxl.styles import Font, PatternFill, Alignment
            from openpyxl.utils import get_column_letter

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = sheet_name[:31]  # Excel sheet name limit

            # Style header row
            header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
            header_font = Font(color="FFFFFF", bold=True)

            for col, header in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col, value=str(header))
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal="center")

            # Write data rows
            for r, row in enumerate(rows, 2):
                for c, val in enumerate(row, 1):
                    ws.cell(row=r, column=c, value=val)
                # Alternate row shading
                if r % 2 == 0:
                    for c in range(1, len(headers) + 1):
                        ws.cell(row=r, column=c).fill = PatternFill(
                            start_color="D6E4F0", end_color="D6E4F0", fill_type="solid"
                        )

            # Auto-fit column widths
            for col_idx, header in enumerate(headers, 1):
                col_letter = get_column_letter(col_idx)
                max_len = len(str(header))
                for row in rows:
                    if col_idx - 1 < len(row):
                        max_len = max(max_len, len(str(row[col_idx - 1])))
                ws.column_dimensions[col_letter].width = min(max_len + 4, 50)

            wb.save(path)
            return f"Spreadsheet saved: {path} ({len(rows)} rows, {len(headers)} columns)."
        except ImportError:
            # Fallback to CSV if openpyxl not installed
            csv_path = path.with_suffix(".csv")
            result = self._write_csv(csv_path, headers, rows)
            return result + " (openpyxl not installed, saved as CSV instead — run: pip install openpyxl)"

    def _write_csv(self, path: Path, headers: list, rows: list) -> str:
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(headers)
            writer.writerows(rows)
        return f"CSV saved: {path} ({len(rows)} rows, {len(headers)} columns)."

    # ── Read ──────────────────────────────────────────────────────────────────

    def _read(self, path: str, sheet_name: str | None, max_rows: int) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"

        ext = p.suffix.lower()
        try:
            if ext == ".xlsx" or ext == ".xls":
                return self._read_xlsx(p, sheet_name, max_rows)
            else:
                return self._read_csv(p, max_rows)
        except Exception as e:
            return f"Could not read spreadsheet: {e}"

    def _read_xlsx(self, path: Path, sheet_name: str | None, max_rows: int) -> str:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
            ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
            rows = list(ws.iter_rows(values_only=True))
            wb.close()
            if not rows:
                return "Spreadsheet is empty."
            headers = [str(h) if h is not None else "" for h in rows[0]]
            data = rows[1:max_rows + 1]
            lines = [" | ".join(headers)]
            lines += [" | ".join(str(v) if v is not None else "" for v in row) for row in data]
            total = len(rows) - 1
            result = f"Spreadsheet '{path.name}' ({total} data rows):\n" + "\n".join(lines)
            if total > max_rows:
                result += f"\n… ({total - max_rows} more rows not shown)"
            return result
        except ImportError:
            return "openpyxl not installed. Run: pip install openpyxl"

    def _read_csv(self, path: Path, max_rows: int) -> str:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            reader = csv.reader(f)
            rows = list(reader)
        if not rows:
            return "CSV is empty."
        headers = rows[0]
        data = rows[1:max_rows + 1]
        lines = [" | ".join(headers)]
        lines += [" | ".join(row) for row in data]
        total = len(rows) - 1
        result = f"CSV '{path.name}' ({total} rows):\n" + "\n".join(lines)
        if total > max_rows:
            result += f"\n… ({total - max_rows} more rows)"
        return result

    # ── Append ────────────────────────────────────────────────────────────────

    def _append(self, path: str, rows: list, sheet_name: str | None) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"
        ext = p.suffix.lower()
        try:
            if ext == ".xlsx":
                try:
                    import openpyxl
                    wb = openpyxl.load_workbook(p)
                    ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.active
                    for row in rows:
                        ws.append([str(v) if v is not None else "" for v in row])
                    wb.save(p)
                    return f"Appended {len(rows)} row(s) to {p.name}."
                except ImportError:
                    return "openpyxl not installed. Run: pip install openpyxl"
            else:
                with open(p, "a", newline="", encoding="utf-8-sig") as f:
                    csv.writer(f).writerows(rows)
                return f"Appended {len(rows)} row(s) to {p.name}."
        except Exception as e:
            return f"Append failed: {e}"

    # ── Chart ─────────────────────────────────────────────────────────────────

    def _create_chart(
        self,
        filename: str,
        headers: list,
        rows: list,
        chart_type: str,
        chart_title: str,
        directory: str,
    ) -> str:
        path = _resolve_path(filename if filename.endswith(".xlsx") else filename + ".xlsx", directory)
        try:
            import openpyxl
            from openpyxl.chart import BarChart, LineChart, PieChart, Reference
            from openpyxl.styles import Font, PatternFill

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Data"

            # Write headers
            for col, h in enumerate(headers, 1):
                cell = ws.cell(row=1, column=col, value=str(h))
                cell.font = Font(bold=True)
                cell.fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
                cell.font = Font(color="FFFFFF", bold=True)

            # Write data
            for r, row in enumerate(rows, 2):
                for c, val in enumerate(row, 1):
                    ws.cell(row=r, column=c, value=val)

            # Build chart
            n_rows = len(rows) + 1
            n_cols = len(headers)

            data_ref = Reference(ws, min_col=2, min_row=1, max_col=n_cols, max_row=n_rows)
            cats_ref = Reference(ws, min_col=1, min_row=2, max_row=n_rows)

            if chart_type == "bar":
                chart = BarChart()
                chart.type = "col"
                chart.grouping = "clustered"
            elif chart_type == "line":
                chart = LineChart()
            else:
                chart = PieChart()

            chart.title = chart_title
            chart.style = 10
            chart.add_data(data_ref, titles_from_data=True)
            if chart_type != "pie":
                chart.set_categories(cats_ref)
            chart.width = 20
            chart.height = 12

            ws.add_chart(chart, "A" + str(n_rows + 3))
            wb.save(path)
            self._open(path)
            return f"Chart spreadsheet saved and opened: {path} ({len(rows)} rows, {chart_type} chart)."
        except ImportError:
            return "openpyxl not installed. Run: pip install openpyxl — falling back to CSV." + \
                   self._write_csv(path.with_suffix(".csv"), headers, rows)
        except Exception as e:
            return f"Chart creation failed: {e}"

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _open(self, path: Path) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(path))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            logger.warning("Could not open file: %s", e)
