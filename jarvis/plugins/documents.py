"""
jarvis/plugins/documents.py - Create Word (.docx) and PowerPoint (.pptx) files directly.

Never fight the UI — Jarvis writes the file itself.
Tools: create_word_doc, create_presentation, doc_to_pdf
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.documents")


def _desktop() -> Path:
    return Path.home() / "Desktop"


def _resolve(filename: str, directory: str) -> Path:
    base = Path(directory).expanduser() if directory else _desktop()
    base.mkdir(parents=True, exist_ok=True)
    return base / filename


def _open_file(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as e:
        logger.warning("Could not open %s: %s", path, e)


class DocumentsPlugin(Plugin):
    name = "documents"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "create_word_doc",
                "description": (
                    "Create a formatted Word (.docx) document directly. "
                    "Use for: reports, letters, summaries, meeting notes, contracts, resumes, "
                    "any document the user wants as a Word file. "
                    "Supports headings, paragraphs, bullet lists, tables, and bold/italic text. "
                    "Opens the file automatically after saving."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {
                            "type": "string",
                            "description": "Filename with .docx extension, e.g. 'report.docx'",
                        },
                        "title": {
                            "type": "string",
                            "description": "Document title shown as a large heading at the top",
                        },
                        "sections": {
                            "type": "array",
                            "description": "List of content sections",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "heading": {"type": "string", "description": "Section heading (optional)"},
                                    "text": {"type": "string", "description": "Paragraph text (optional)"},
                                    "bullets": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "description": "Bullet list items (optional)",
                                    },
                                    "table": {
                                        "type": "object",
                                        "description": "Table data (optional)",
                                        "properties": {
                                            "headers": {"type": "array", "items": {"type": "string"}},
                                            "rows": {"type": "array", "items": {"type": "array", "items": {}}},
                                        },
                                    },
                                },
                            },
                        },
                        "directory": {
                            "type": "string",
                            "description": "Save location (default: Desktop)",
                        },
                    },
                    "required": ["filename", "sections"],
                },
            },
            {
                "name": "create_presentation",
                "description": (
                    "Create a PowerPoint (.pptx) presentation directly. "
                    "Use for: slideshows, business presentations, school projects, pitch decks. "
                    "Each slide has a title and content (bullets, text, or image). "
                    "Opens the file automatically after saving."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "filename": {
                            "type": "string",
                            "description": "Filename with .pptx extension, e.g. 'presentation.pptx'",
                        },
                        "title": {
                            "type": "string",
                            "description": "Presentation title for the first slide",
                        },
                        "subtitle": {
                            "type": "string",
                            "description": "Subtitle for the title slide",
                        },
                        "slides": {
                            "type": "array",
                            "description": "List of slides (after the title slide)",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "title": {"type": "string", "description": "Slide title"},
                                    "bullets": {
                                        "type": "array",
                                        "items": {"type": "string"},
                                        "description": "Bullet points for this slide",
                                    },
                                    "text": {"type": "string", "description": "Full text paragraph instead of bullets"},
                                    "image_path": {"type": "string", "description": "Path to an image to embed"},
                                },
                                "required": ["title"],
                            },
                        },
                        "theme": {
                            "type": "string",
                            "enum": ["dark", "light", "blue", "green"],
                            "description": "Color theme (default: dark)",
                            "default": "dark",
                        },
                        "directory": {
                            "type": "string",
                            "description": "Save location (default: Desktop)",
                        },
                    },
                    "required": ["filename", "title", "slides"],
                },
            },
            {
                "name": "read_word_doc",
                "description": "Read and extract text content from a Word (.docx) file.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Full path to the .docx file"},
                        "max_chars": {"type": "integer", "description": "Max chars to return (default 4000)", "default": 4000},
                    },
                    "required": ["path"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "create_word_doc":
                return self._create_word(
                    args["filename"],
                    args.get("title", ""),
                    args.get("sections", []),
                    args.get("directory", ""),
                )
            case "create_presentation":
                return self._create_pptx(
                    args["filename"],
                    args["title"],
                    args.get("subtitle", ""),
                    args.get("slides", []),
                    args.get("theme", "dark"),
                    args.get("directory", ""),
                )
            case "read_word_doc":
                return self._read_word(args["path"], int(args.get("max_chars", 4000)))
        return f"Unknown documents tool: {tool_name}"

    # ── Word ──────────────────────────────────────────────────────────────────

    def _create_word(self, filename: str, title: str, sections: list, directory: str) -> str:
        if not filename.endswith(".docx"):
            filename += ".docx"
        path = _resolve(filename, directory)
        try:
            from docx import Document
            from docx.shared import Pt, RGBColor
            from docx.enum.text import WD_ALIGN_PARAGRAPH
        except ImportError:
            return "python-docx not installed. Run: pip install python-docx"

        doc = Document()

        # Style the document
        style = doc.styles["Normal"]
        style.font.name = "Calibri"
        style.font.size = Pt(11)

        # Title
        if title:
            p = doc.add_heading(title, level=0)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # Sections
        for section in sections:
            heading = section.get("heading", "")
            text = section.get("text", "")
            bullets = section.get("bullets", [])
            table_data = section.get("table")

            if heading:
                doc.add_heading(heading, level=1)

            if text:
                doc.add_paragraph(text)

            for bullet in bullets:
                doc.add_paragraph(str(bullet), style="List Bullet")

            if table_data and isinstance(table_data, dict):
                headers = table_data.get("headers", [])
                rows = table_data.get("rows", [])
                if headers:
                    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
                    table.style = "Table Grid"
                    # Header row
                    hdr_cells = table.rows[0].cells
                    for i, h in enumerate(headers):
                        hdr_cells[i].text = str(h)
                        hdr_cells[i].paragraphs[0].runs[0].bold = True
                    # Data rows
                    for r_idx, row in enumerate(rows, 1):
                        row_cells = table.rows[r_idx].cells
                        for c_idx, val in enumerate(row):
                            if c_idx < len(headers):
                                row_cells[c_idx].text = str(val)

            doc.add_paragraph()  # spacer

        doc.save(str(path))
        _open_file(path)
        return f"Word document saved and opened: {path}"

    # ── PowerPoint ────────────────────────────────────────────────────────────

    _THEMES = {
        "dark":  {"bg": "1a1a2e", "title_fg": "e94560", "body_fg": "ffffff", "accent": "16213e"},
        "light": {"bg": "ffffff", "title_fg": "2c3e50", "body_fg": "333333", "accent": "ecf0f1"},
        "blue":  {"bg": "1F4E79", "title_fg": "ffd700", "body_fg": "ffffff", "accent": "2e75b6"},
        "green": {"bg": "1a3a2a", "title_fg": "2ecc71", "body_fg": "ffffff", "accent": "27ae60"},
    }

    def _hex_to_rgb(self, hex_str: str):
        from pptx.util import Pt
        from pptx.dml.color import RGBColor as PptxRGB
        h = hex_str.lstrip("#")
        return PptxRGB(int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))

    def _create_pptx(
        self, filename: str, title: str, subtitle: str, slides: list, theme: str, directory: str
    ) -> str:
        if not filename.endswith(".pptx"):
            filename += ".pptx"
        path = _resolve(filename, directory)
        # If the file is locked (open in PowerPoint), use a numbered variant
        if path.exists():
            stem = path.stem
            counter = 2
            while path.exists():
                try:
                    path.open("r+b").close()
                    break  # File is writable — safe to overwrite
                except PermissionError:
                    path = path.parent / f"{stem}_{counter}.pptx"
                    counter += 1
        try:
            from pptx import Presentation
            from pptx.util import Inches, Pt, Emu
            from pptx.dml.color import RGBColor as PptxRGB
            from pptx.enum.text import PP_ALIGN
        except ImportError:
            return "python-pptx not installed. Run: pip install python-pptx"

        colors = self._THEMES.get(theme, self._THEMES["dark"])
        prs = Presentation()
        prs.slide_width = Inches(13.33)
        prs.slide_height = Inches(7.5)
        blank_layout = prs.slide_layouts[6]  # Blank

        def add_bg(slide, color_hex: str):
            from pptx.util import Emu
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = self._hex_to_rgb(color_hex)

        def add_text_box(slide, text: str, left, top, width, height,
                         font_size=24, bold=False, color_hex="ffffff", align=PP_ALIGN.LEFT):
            txBox = slide.shapes.add_textbox(left, top, width, height)
            tf = txBox.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.text = text
            p.alignment = align
            run = p.runs[0]
            run.font.size = Pt(font_size)
            run.font.bold = bold
            run.font.color.rgb = self._hex_to_rgb(color_hex)

        # Title slide
        slide = prs.slides.add_slide(blank_layout)
        add_bg(slide, colors["bg"])
        add_text_box(slide, title,
                     Inches(1), Inches(2.5), Inches(11.33), Inches(1.5),
                     font_size=44, bold=True, color_hex=colors["title_fg"], align=PP_ALIGN.CENTER)
        if subtitle:
            add_text_box(slide, subtitle,
                         Inches(1), Inches(4.2), Inches(11.33), Inches(0.8),
                         font_size=22, color_hex=colors["body_fg"], align=PP_ALIGN.CENTER)

        # Content slides
        for slide_data in slides:
            slide = prs.slides.add_slide(blank_layout)
            add_bg(slide, colors["bg"])

            # Accent bar at top
            from pptx.util import Emu, Pt
            bar = slide.shapes.add_shape(
                1,  # MSO_SHAPE_TYPE.RECTANGLE
                Inches(0), Inches(0), Inches(13.33), Inches(1.2)
            )
            bar.fill.solid()
            bar.fill.fore_color.rgb = self._hex_to_rgb(colors["accent"])
            bar.line.fill.background()

            # Slide title
            add_text_box(slide, slide_data.get("title", ""),
                         Inches(0.3), Inches(0.15), Inches(12.5), Inches(0.9),
                         font_size=28, bold=True, color_hex=colors["title_fg"])

            # Content
            image_path = slide_data.get("image_path")
            bullets = slide_data.get("bullets", [])
            text = slide_data.get("text", "")

            content_top = Inches(1.4)
            content_left = Inches(0.5)
            content_w = Inches(8) if image_path else Inches(12.3)
            content_h = Inches(5.5)

            if bullets:
                txBox = slide.shapes.add_textbox(content_left, content_top, content_w, content_h)
                tf = txBox.text_frame
                tf.word_wrap = True
                for i, bullet in enumerate(bullets):
                    p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                    p.text = f"• {bullet}"
                    p.runs[0].font.size = Pt(18)
                    p.runs[0].font.color.rgb = self._hex_to_rgb(colors["body_fg"])
                    p.space_before = Pt(6)
            elif text:
                add_text_box(slide, text, content_left, content_top, content_w, content_h,
                             font_size=18, color_hex=colors["body_fg"])

            # Embed image if provided
            if image_path:
                img_p = Path(image_path).expanduser()
                if img_p.exists():
                    try:
                        slide.shapes.add_picture(
                            str(img_p), Inches(8.8), Inches(1.4), Inches(4.3), Inches(5.5)
                        )
                    except Exception:
                        pass

        prs.save(str(path))
        _open_file(path)
        return f"Presentation saved and opened: {path} ({len(slides) + 1} slides, {theme} theme)."

    # ── Read Word ─────────────────────────────────────────────────────────────

    def _read_word(self, path: str, max_chars: int) -> str:
        p = Path(path).expanduser()
        if not p.exists():
            return f"File not found: {path}"
        try:
            from docx import Document
            doc = Document(str(p))
            text = "\n".join(para.text for para in doc.paragraphs if para.text.strip())
            if not text:
                return "Document is empty or has no readable text."
            if len(text) > max_chars:
                return f"{p.name} ({len(text)} chars, first {max_chars}):\n{text[:max_chars]}…"
            return f"{p.name}:\n{text}"
        except ImportError:
            return "python-docx not installed. Run: pip install python-docx"
        except Exception as e:
            return f"Could not read document: {e}"
