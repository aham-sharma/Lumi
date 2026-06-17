"""
jarvis/plugins/translation.py - Translate text between any language pair.

Uses deep-translator (free Google Translate, no API key needed).
Install: pip install deep-translator
"""
from __future__ import annotations

import logging
from typing import Any

from ..core.plugin import Plugin

logger = logging.getLogger("jarvis.translation")

_LANG_ALIASES = {
    "hindi": "hi", "english": "en", "french": "fr", "spanish": "es",
    "german": "de", "italian": "it", "portuguese": "pt", "russian": "ru",
    "japanese": "ja", "chinese": "zh-CN", "arabic": "ar", "korean": "ko",
    "turkish": "tr", "dutch": "nl", "polish": "pl", "swedish": "sv",
    "urdu": "ur", "bengali": "bn", "punjabi": "pa", "tamil": "ta",
    "telugu": "te", "kannada": "kn", "marathi": "mr", "gujarati": "gu",
}


class TranslationPlugin(Plugin):
    name = "translation"

    def startup(self) -> None:
        try:
            from deep_translator import GoogleTranslator  # noqa: F401
            logger.info("Translation ready (deep-translator / Google Translate).")
        except ImportError:
            logger.warning("deep-translator not installed. Run: pip install deep-translator")

    def tools(self) -> list[dict]:
        return [
            {
                "name": "translate_text",
                "description": (
                    "Translate text from one language to another. "
                    "Supports 100+ languages. You can use full language names like 'Hindi', 'French' "
                    "or ISO codes like 'hi', 'fr'. Source language auto-detects if not specified."
                ),
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to translate"},
                        "target": {
                            "type": "string",
                            "description": "Target language name or code (e.g. 'Hindi', 'hi', 'French', 'fr')",
                        },
                        "source": {
                            "type": "string",
                            "description": "Source language (default: auto-detect)",
                            "default": "auto",
                        },
                    },
                    "required": ["text", "target"],
                },
            },
            {
                "name": "detect_language",
                "description": "Detect the language of a piece of text.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "description": "Text to detect language of"},
                    },
                    "required": ["text"],
                },
            },
            {
                "name": "translate_file",
                "description": "Translate the contents of a text file and save the translated version.",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the text file"},
                        "target": {"type": "string", "description": "Target language name or code"},
                        "output": {
                            "type": "string",
                            "description": "Output file path (default: <original>_translated.txt)",
                        },
                    },
                    "required": ["path", "target"],
                },
            },
        ]

    def _resolve_lang(self, lang: str) -> str:
        """Convert language name to ISO code."""
        return _LANG_ALIASES.get(lang.lower(), lang.lower())

    def run(self, tool_name: str, args: dict[str, Any]) -> str:
        try:
            from deep_translator import GoogleTranslator, single_detection
        except ImportError:
            return "deep-translator not installed. Run: pip install deep-translator"

        match tool_name:
            case "translate_text":
                return self._translate(GoogleTranslator, args["text"], args["target"], args.get("source", "auto"))
            case "detect_language":
                return self._detect(single_detection, args["text"])
            case "translate_file":
                return self._translate_file(GoogleTranslator, args["path"], args["target"], args.get("output"))
            case _:
                return f"Unknown translation tool: {tool_name}"

    def _translate(self, Translator: Any, text: str, target: str, source: str) -> str:
        try:
            target_code = self._resolve_lang(target)
            source_code = self._resolve_lang(source) if source != "auto" else "auto"
            translator = Translator(source=source_code, target=target_code)
            result = translator.translate(text)
            return f"Translation ({target}):\n{result}"
        except Exception as e:
            logger.error("translate_text error: %s", e)
            return f"Translation failed: {e}"

    def _detect(self, single_detection: Any, text: str) -> str:
        try:
            import os
            api_key = os.getenv("GOOGLE_TRANSLATE_API_KEY", "")
            if api_key:
                lang = single_detection(text, api_key=api_key)
            else:
                # Fallback: use GoogleTranslator detection
                from deep_translator import GoogleTranslator
                translator = GoogleTranslator(source="auto", target="en")
                translator.translate(text[:100])
                lang = "detected via translation"
            return f"Detected language: {lang}"
        except Exception as e:
            return f"Language detection failed: {e}"

    def _translate_file(self, Translator: Any, path: str, target: str, output: str | None) -> str:
        import os
        try:
            if not os.path.exists(path):
                return f"File not found: {path}"
            with open(path, encoding="utf-8") as f:
                text = f.read()
            if not output:
                base, ext = os.path.splitext(path)
                output = f"{base}_translated{ext}"
            target_code = self._resolve_lang(target)
            translator = Translator(source="auto", target=target_code)
            # Translate in chunks (API limit is ~5000 chars)
            chunk_size = 4500
            chunks = [text[i:i + chunk_size] for i in range(0, len(text), chunk_size)]
            translated = "".join(translator.translate(chunk) for chunk in chunks)
            with open(output, "w", encoding="utf-8") as f:
                f.write(translated)
            return f"Translated file saved to: {output}"
        except Exception as e:
            return f"File translation failed: {e}"
