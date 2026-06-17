"""
jarvis/plugins/image_tools.py - Image processing, conversion, and PDF operations.

Tools: resize_images, convert_image, images_to_pdf, pdf_to_images,
       add_text_to_image, combine_images, compress_image, bulk_convert
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.image_tools")


class ImageToolsPlugin(Plugin):
    name = "image_tools"

    def tools(self) -> list[dict]:
        return [
            {
                "name": "images_to_pdf",
                "description": (
                    "Combine one or more images (JPG, PNG, etc.) into a single PDF file. "
                    "Use when user says 'combine these photos into a PDF', "
                    "'make a PDF from these images', 'merge photos into one file'."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "image_paths": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of image file paths in the order they should appear",
                        },
                        "image_folder": {
                            "type": "string",
                            "description": "Alternative: folder path — all images in this folder will be combined",
                        },
                        "output": {
                            "type": "string",
                            "description": "Output PDF path (default: Desktop/combined.pdf)",
                        },
                    },
                },
            },
            {
                "name": "resize_image",
                "description": (
                    "Resize a single image or all images in a folder to given dimensions or percentage. "
                    "Use for: making images smaller, preparing for upload, fitting a size limit."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Image file path OR folder path to resize all images inside",
                        },
                        "width": {"type": "integer", "description": "Target width in pixels (optional)"},
                        "height": {"type": "integer", "description": "Target height in pixels (optional)"},
                        "percent": {
                            "type": "integer",
                            "description": "Scale by percentage, e.g. 50 = half size (alternative to width/height)",
                        },
                        "output_folder": {
                            "type": "string",
                            "description": "Where to save resized images (default: same folder with '_resized' suffix)",
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "convert_image",
                "description": (
                    "Convert an image or all images in a folder to a different format. "
                    "Supported formats: png, jpg, jpeg, bmp, gif, webp, ico, tiff."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {
                            "type": "string",
                            "description": "Image file path OR folder of images to convert",
                        },
                        "to_format": {
                            "type": "string",
                            "description": "Target format: png, jpg, webp, bmp, gif, tiff",
                        },
                        "output_folder": {
                            "type": "string",
                            "description": "Where to save converted files (default: same folder)",
                        },
                    },
                    "required": ["path", "to_format"],
                },
            },
            {
                "name": "compress_image",
                "description": (
                    "Compress an image to reduce file size while keeping it visually similar. "
                    "Good for sending images on WhatsApp, email attachments, web upload."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Image file path"},
                        "quality": {
                            "type": "integer",
                            "description": "Quality 1-95 (default 70, lower = smaller file)",
                            "default": 70,
                        },
                        "max_size_kb": {
                            "type": "integer",
                            "description": "Target maximum file size in KB (optional)",
                        },
                        "output": {
                            "type": "string",
                            "description": "Output path (default: overwrites original)",
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "add_text_to_image",
                "description": (
                    "Add text overlay (watermark, caption, label) to an image. "
                    "Use for: watermarking photos, adding captions, labeling screenshots."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Image file path"},
                        "text": {"type": "string", "description": "Text to add"},
                        "position": {
                            "type": "string",
                            "enum": ["top-left", "top-center", "top-right",
                                     "center", "bottom-left", "bottom-center", "bottom-right"],
                            "default": "bottom-right",
                        },
                        "font_size": {"type": "integer", "description": "Font size in pixels (default 36)", "default": 36},
                        "color": {"type": "string", "description": "Text color as hex or name e.g. 'white', 'ff0000'", "default": "white"},
                        "output": {"type": "string", "description": "Output path (default: overwrites original)"},
                    },
                    "required": ["path", "text"],
                },
            },
            {
                "name": "combine_images",
                "description": (
                    "Place multiple images side-by-side (horizontal) or stacked (vertical) into one image. "
                    "Use for: making collages, comparison images, before/after photos."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "image_paths": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "List of image paths to combine",
                        },
                        "direction": {
                            "type": "string",
                            "enum": ["horizontal", "vertical"],
                            "default": "horizontal",
                        },
                        "output": {"type": "string", "description": "Output path (default: Desktop/combined.png)"},
                    },
                    "required": ["image_paths"],
                },
            },
            {
                "name": "get_image_info",
                "description": "Get information about an image: dimensions, format, file size, color mode.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Image file path"},
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "download_image",
                "description": "Download an image from a URL and save it to disk.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "url": {"type": "string", "description": "Image URL"},
                        "output": {"type": "string", "description": "Save path (default: Desktop/downloaded_image.jpg)"},
                    },
                    "required": ["url"],
                },
            },
        ]

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        match tool_name:
            case "images_to_pdf":
                return self._images_to_pdf(
                    args.get("image_paths", []),
                    args.get("image_folder", ""),
                    args.get("output", ""),
                )
            case "resize_image":
                return self._resize(
                    args["path"],
                    args.get("width"), args.get("height"), args.get("percent"),
                    args.get("output_folder", ""),
                )
            case "convert_image":
                return self._convert(args["path"], args["to_format"], args.get("output_folder", ""))
            case "compress_image":
                return self._compress(
                    args["path"],
                    int(args.get("quality", 70)),
                    args.get("max_size_kb"),
                    args.get("output", ""),
                )
            case "add_text_to_image":
                return self._add_text(
                    args["path"], args["text"],
                    args.get("position", "bottom-right"),
                    int(args.get("font_size", 36)),
                    args.get("color", "white"),
                    args.get("output", ""),
                )
            case "combine_images":
                return self._combine(
                    args["image_paths"],
                    args.get("direction", "horizontal"),
                    args.get("output", ""),
                )
            case "get_image_info":
                return self._info(args["path"])
            case "download_image":
                return self._download(args["url"], args.get("output", ""))
        return f"Unknown image tool: {tool_name}"

    def _load(self, path: str):
        from PIL import Image
        p = Path(path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"Image not found: {path}")
        return Image.open(p), p

    def _open_file(self, path: Path) -> None:
        try:
            if os.name == "nt":
                os.startfile(str(path))
            else:
                import subprocess
                subprocess.Popen(["xdg-open", str(path)])
        except Exception:
            pass

    # ── Images to PDF ─────────────────────────────────────────────────────────

    def _images_to_pdf(self, image_paths: list, image_folder: str, output: str) -> str:
        try:
            from PIL import Image
        except ImportError:
            return "Pillow not installed. Run: pip install Pillow"

        # Collect images
        paths: list[Path] = []
        if image_folder:
            folder = Path(image_folder).expanduser()
            if not folder.exists():
                return f"Folder not found: {image_folder}"
            exts = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff"}
            paths = sorted(f for f in folder.iterdir() if f.suffix.lower() in exts)
        elif image_paths:
            paths = [Path(p).expanduser() for p in image_paths]
        else:
            return "Provide image_paths or image_folder."

        if not paths:
            return "No images found."

        missing = [str(p) for p in paths if not p.exists()]
        if missing:
            return f"Images not found: {', '.join(missing)}"

        out_path = Path(output).expanduser() if output else Path.home() / "Desktop" / "combined.pdf"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            images = [Image.open(p).convert("RGB") for p in paths]
            images[0].save(
                str(out_path), save_all=True,
                append_images=images[1:], resolution=150
            )
            self._open_file(out_path)
            return f"PDF created with {len(images)} image(s): {out_path}"
        except Exception as e:
            return f"PDF creation failed: {e}"

    # ── Resize ────────────────────────────────────────────────────────────────

    def _resize(self, path: str, width, height, percent, output_folder: str) -> str:
        try:
            from PIL import Image
        except ImportError:
            return "Pillow not installed. Run: pip install Pillow"

        p = Path(path).expanduser()
        targets = sorted(p.rglob("*.jpg") + p.rglob("*.png") + p.rglob("*.jpeg")) \
            if p.is_dir() else [p]

        if not targets:
            return f"No images found in {path}"

        out_base = Path(output_folder).expanduser() if output_folder else None
        results = []

        for img_path in targets:
            try:
                img = Image.open(img_path)
                orig_w, orig_h = img.size

                if percent:
                    new_w = int(orig_w * percent / 100)
                    new_h = int(orig_h * percent / 100)
                elif width and height:
                    new_w, new_h = width, height
                elif width:
                    ratio = width / orig_w
                    new_w, new_h = width, int(orig_h * ratio)
                elif height:
                    ratio = height / orig_h
                    new_w, new_h = int(orig_w * ratio), height
                else:
                    return "Provide width, height, or percent."

                img_resized = img.resize((new_w, new_h), Image.LANCZOS)
                save_path = (out_base / img_path.name) if out_base else img_path
                if out_base:
                    out_base.mkdir(parents=True, exist_ok=True)
                img_resized.save(str(save_path))
                results.append(f"{img_path.name}: {orig_w}x{orig_h} → {new_w}x{new_h}")
            except Exception as e:
                results.append(f"{img_path.name}: FAILED ({e})")

        return f"Resized {len(results)} image(s):\n" + "\n".join(results)

    # ── Convert ───────────────────────────────────────────────────────────────

    def _convert(self, path: str, to_format: str, output_folder: str) -> str:
        try:
            from PIL import Image
        except ImportError:
            return "Pillow not installed. Run: pip install Pillow"

        fmt = to_format.lower().lstrip(".")
        pil_fmt = {"jpg": "JPEG", "jpeg": "JPEG"}.get(fmt, fmt.upper())

        p = Path(path).expanduser()
        image_exts = {".jpg", ".jpeg", ".png", ".bmp", ".gif", ".webp", ".tiff", ".ico"}
        targets = sorted(f for f in p.rglob("*") if f.suffix.lower() in image_exts) \
            if p.is_dir() else [p] if p.exists() else []

        if not targets:
            return f"No images found at {path}"

        out_base = Path(output_folder).expanduser() if output_folder else None
        results = []

        for img_path in targets:
            try:
                img = Image.open(img_path)
                if pil_fmt == "JPEG" and img.mode in ("RGBA", "P"):
                    img = img.convert("RGB")
                new_name = img_path.with_suffix("." + fmt).name
                save_path = (out_base / new_name) if out_base else img_path.with_suffix("." + fmt)
                if out_base:
                    out_base.mkdir(parents=True, exist_ok=True)
                img.save(str(save_path), format=pil_fmt)
                results.append(f"{img_path.name} → {save_path.name}")
            except Exception as e:
                results.append(f"{img_path.name}: FAILED ({e})")

        return f"Converted {len(results)} image(s) to .{fmt}:\n" + "\n".join(results)

    # ── Compress ──────────────────────────────────────────────────────────────

    def _compress(self, path: str, quality: int, max_size_kb, output: str) -> str:
        try:
            from PIL import Image
        except ImportError:
            return "Pillow not installed."

        img, p = self._load(path)
        out = Path(output).expanduser() if output else p
        original_size = p.stat().st_size // 1024

        if img.mode in ("RGBA", "P") and out.suffix.lower() in (".jpg", ".jpeg"):
            img = img.convert("RGB")

        if max_size_kb:
            q = 95
            while q > 10:
                import io
                buf = io.BytesIO()
                img.save(buf, format="JPEG", quality=q, optimize=True)
                if buf.tell() // 1024 <= max_size_kb:
                    break
                q -= 5
            img.save(str(out), format="JPEG", quality=q, optimize=True)
        else:
            img.save(str(out), quality=quality, optimize=True)

        new_size = out.stat().st_size // 1024
        return f"Compressed {p.name}: {original_size}KB → {new_size}KB. Saved to {out}"

    # ── Add text ──────────────────────────────────────────────────────────────

    def _add_text(self, path: str, text: str, position: str, font_size: int, color: str, output: str) -> str:
        try:
            from PIL import Image, ImageDraw, ImageFont
        except ImportError:
            return "Pillow not installed."

        img, p = self._load(path)
        draw = ImageDraw.Draw(img)
        w, h = img.size

        # Parse color
        if color.startswith("#"):
            color = color[1:]
        if len(color) == 6 and all(c in "0123456789abcdefABCDEF" for c in color):
            r, g, b = int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)
            color_rgb: Any = (r, g, b)
        else:
            color_rgb = color

        try:
            font = ImageFont.truetype("arial.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()

        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        margin = 15

        positions = {
            "top-left":      (margin, margin),
            "top-center":    ((w - tw) // 2, margin),
            "top-right":     (w - tw - margin, margin),
            "center":        ((w - tw) // 2, (h - th) // 2),
            "bottom-left":   (margin, h - th - margin),
            "bottom-center": ((w - tw) // 2, h - th - margin),
            "bottom-right":  (w - tw - margin, h - th - margin),
        }
        xy = positions.get(position, positions["bottom-right"])
        draw.text(xy, text, font=font, fill=color_rgb)

        out = Path(output).expanduser() if output else p
        img.save(str(out))
        return f"Text added to {out.name} at {position}."

    # ── Combine ───────────────────────────────────────────────────────────────

    def _combine(self, image_paths: list, direction: str, output: str) -> str:
        try:
            from PIL import Image
        except ImportError:
            return "Pillow not installed."

        images = []
        for ip in image_paths:
            p = Path(ip).expanduser()
            if not p.exists():
                return f"Image not found: {ip}"
            images.append(Image.open(p).convert("RGB"))

        if not images:
            return "No images provided."

        if direction == "horizontal":
            total_w = sum(i.width for i in images)
            max_h = max(i.height for i in images)
            canvas = Image.new("RGB", (total_w, max_h), (255, 255, 255))
            x = 0
            for img in images:
                canvas.paste(img, (x, 0))
                x += img.width
        else:
            max_w = max(i.width for i in images)
            total_h = sum(i.height for i in images)
            canvas = Image.new("RGB", (max_w, total_h), (255, 255, 255))
            y = 0
            for img in images:
                canvas.paste(img, (0, y))
                y += img.height

        out = Path(output).expanduser() if output else Path.home() / "Desktop" / "combined.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        canvas.save(str(out))
        self._open_file(out)
        return f"Combined {len(images)} images ({direction}) → {out}"

    # ── Info ──────────────────────────────────────────────────────────────────

    def _info(self, path: str) -> str:
        try:
            from PIL import Image
            img, p = self._load(path)
            size_kb = p.stat().st_size // 1024
            return (
                f"{p.name}: {img.width}x{img.height}px, "
                f"format={img.format}, mode={img.mode}, size={size_kb}KB"
            )
        except FileNotFoundError as e:
            return str(e)
        except ImportError:
            return "Pillow not installed."
        except Exception as e:
            return f"Could not read image info: {e}"

    # ── Download ──────────────────────────────────────────────────────────────

    def _download(self, url: str, output: str) -> str:
        import urllib.request
        if not url.startswith(("http://", "https://")):
            return f"Invalid URL: {url}"
        try:
            ext = Path(url.split("?")[0]).suffix or ".jpg"
            out = Path(output).expanduser() if output else Path.home() / "Desktop" / f"downloaded_image{ext}"
            out.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                out.write_bytes(resp.read())
            size_kb = out.stat().st_size // 1024
            self._open_file(out)
            return f"Downloaded image ({size_kb}KB) → {out}"
        except Exception as e:
            return f"Download failed: {e}"
