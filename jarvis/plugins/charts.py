"""
jarvis/plugins/charts.py - Generate charts as PNG images and create PDF documents.

Tools: create_chart, create_pdf
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.charts")


def _desktop() -> Path:
    return Path.home() / "Desktop"


def _resolve(filename: str, directory: str) -> Path:
    base = Path(directory).expanduser() if directory else _desktop()
    base.mkdir(parents=True, exist_ok=True)
    return base / filename


def _open(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))
    except Exception:
        pass


class ChartsPlugin(Plugin):
    name = "charts"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "create_chart",
                "description": (
                    "Generate a chart or graph and save it as a PNG image. "
                    "Types: bar, line, pie, scatter, histogram. "
                    "Use to visualize data, spending breakdowns, trends, comparisons."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "chart_type": {
                            "type": "string",
                            "enum": ["bar", "line", "pie", "scatter", "histogram"],
                        },
                        "title": {"type": "string"},
                        "values": {
                            "type": "array",
                            "items": {"type": "number"},
                            "description": "Data values",
                        },
                        "labels": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Category labels (x-axis / pie slice names)",
                        },
                        "x_label": {"type": "string"},
                        "y_label": {"type": "string"},
                        "color": {"type": "string", "default": "steelblue"},
                        "filename": {"type": "string", "default": "chart.png"},
                        "directory": {"type": "string", "description": "Save directory (default: Desktop)"},
                    },
                    "required": ["chart_type", "title", "values"],
                },
            },
            {
                "name": "create_pdf",
                "description": (
                    "Create a formatted PDF document with headings, paragraphs, bullet lists, and tables. "
                    "Use for reports, summaries, structured documents."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string", "description": "Output .pdf filename"},
                        "title": {"type": "string"},
                        "sections": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "heading": {"type": "string"},
                                    "text": {"type": "string"},
                                    "bullets": {"type": "array", "items": {"type": "string"}},
                                    "table": {
                                        "type": "object",
                                        "properties": {
                                            "headers": {"type": "array", "items": {"type": "string"}},
                                            "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                                        },
                                    },
                                },
                            },
                        },
                        "directory": {"type": "string"},
                    },
                    "required": ["filename", "sections"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "create_chart":
                return self._create_chart(args)
            case "create_pdf":
                return self._create_pdf(args)
        return f"Unknown charts tool: {tool_name}"

    def _create_chart(self, args: dict) -> str:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            return "matplotlib not installed. Run: pip install matplotlib"

        chart_type = args["chart_type"]
        title = args["title"]
        values = args["values"]
        labels = args.get("labels") or [str(i) for i in range(len(values))]
        color = args.get("color", "steelblue")
        filename = args.get("filename", "chart.png")
        if not filename.endswith(".png"):
            filename += ".png"
        out = _resolve(filename, args.get("directory", ""))

        fig, ax = plt.subplots(figsize=(10, 6))
        fig.patch.set_facecolor("#1a1a2e")
        ax.set_facecolor("#16213e")
        for item in [ax.title, ax.xaxis.label, ax.yaxis.label]:
            item.set_color("white")
        ax.tick_params(colors="white")
        for spine in ax.spines.values():
            spine.set_edgecolor("#444")

        try:
            if chart_type == "bar":
                ax.bar(labels, values, color=color)
            elif chart_type == "line":
                ax.plot(labels, values, color=color, marker="o", linewidth=2)
            elif chart_type == "pie":
                ax.pie(values, labels=labels, autopct="%1.1f%%", startangle=90)
            elif chart_type == "scatter":
                ax.scatter(range(len(values)), values, color=color)
            elif chart_type == "histogram":
                ax.hist(values, bins=min(20, len(values)), color=color)

            ax.set_title(title, fontsize=16, pad=15, color="white")
            if args.get("x_label"):
                ax.set_xlabel(args["x_label"])
            if args.get("y_label"):
                ax.set_ylabel(args["y_label"])

            plt.tight_layout()
            plt.savefig(str(out), dpi=150, bbox_inches="tight", facecolor=fig.get_facecolor())
            plt.close(fig)
            _open(out)
            return f"Chart saved: {out}"
        except Exception as e:
            plt.close(fig)
            return f"Chart creation failed: {e}"

    def _create_pdf(self, args: dict) -> str:
        try:
            from fpdf import FPDF
        except ImportError:
            return "fpdf2 not installed. Run: pip install fpdf2"

        filename = args["filename"]
        if not filename.endswith(".pdf"):
            filename += ".pdf"
        out = _resolve(filename, args.get("directory", ""))

        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()

        if args.get("title"):
            pdf.set_font("Helvetica", "B", 20)
            pdf.cell(0, 12, args["title"], ln=True, align="C")
            pdf.ln(4)

        for sec in args.get("sections", []):
            if sec.get("heading"):
                pdf.set_font("Helvetica", "B", 14)
                pdf.cell(0, 8, sec["heading"], ln=True)
                pdf.ln(2)
            if sec.get("text"):
                pdf.set_font("Helvetica", "", 11)
                pdf.multi_cell(0, 6, sec["text"])
                pdf.ln(3)
            for bullet in sec.get("bullets", []):
                pdf.set_font("Helvetica", "", 11)
                pdf.cell(6)
                pdf.multi_cell(0, 6, f"• {bullet}")
            table = sec.get("table")
            if table and isinstance(table, dict):
                headers = table.get("headers", [])
                rows = table.get("rows", [])
                if headers:
                    pdf.ln(3)
                    col_w = (pdf.w - 2 * pdf.l_margin) / len(headers)
                    pdf.set_font("Helvetica", "B", 10)
                    pdf.set_fill_color(30, 30, 80)
                    pdf.set_text_color(255, 255, 255)
                    for h in headers:
                        pdf.cell(col_w, 7, str(h), border=1, fill=True)
                    pdf.ln()
                    pdf.set_font("Helvetica", "", 10)
                    pdf.set_text_color(0, 0, 0)
                    for row in rows:
                        for val in row[: len(headers)]:
                            pdf.cell(col_w, 6, str(val), border=1)
                        pdf.ln()
            pdf.ln(4)

        pdf.output(str(out))
        _open(out)
        return f"PDF saved: {out}"
