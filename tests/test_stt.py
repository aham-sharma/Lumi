"""
Tests for jarvis.core.stt helpers and pipeline behavior.
"""
from __future__ import annotations

from unittest.mock import MagicMock, call, patch

import numpy as np


def test_build_groq_transcription_kwargs_uses_en_language_and_prompt_by_default():
    from jarvis.core import stt

    old_language = stt._GROQ_LANGUAGE
    old_prompt = stt._GROQ_PROMPT
    old_model = stt._GROQ_MODEL
    try:
        stt._GROQ_LANGUAGE = ""
        stt._GROQ_PROMPT = "Jarvis prompt"
        stt._GROQ_MODEL = "whisper-large-v3-turbo"
        kwargs = stt._build_groq_transcription_kwargs()
    finally:
        stt._GROQ_LANGUAGE = old_language
        stt._GROQ_PROMPT = old_prompt
        stt._GROQ_MODEL = old_model

    assert kwargs["model"] == "whisper-large-v3-turbo"
    assert kwargs["temperature"] == 0.0
    assert kwargs["language"] == "en"
    assert kwargs["prompt"] == "Jarvis prompt"


def test_build_groq_transcription_kwargs_respects_configured_language():
    from jarvis.core import stt

    old_language = stt._GROQ_LANGUAGE
    old_prompt = stt._GROQ_PROMPT
    try:
        stt._GROQ_LANGUAGE = "hi"
        stt._GROQ_PROMPT = "Jarvis prompt"
        kwargs = stt._build_groq_transcription_kwargs()
    finally:
        stt._GROQ_LANGUAGE = old_language
        stt._GROQ_PROMPT = old_prompt

    assert kwargs["language"] == "hi"
    assert kwargs["prompt"] == "Jarvis prompt"


def test_calibrate_ambient_enables_dynamic_recognizer_tuning():
    from jarvis.core import stt

    microphone = MagicMock()
    microphone.__enter__.return_value = MagicMock()
    microphone.__exit__.return_value = False

    old_calibrated = stt._calibrated
    old_settings = (
        stt._recognizer.dynamic_energy_threshold,
        stt._recognizer.dynamic_energy_adjustment_damping,
        stt._recognizer.dynamic_energy_ratio,
        stt._recognizer.pause_threshold,
        stt._recognizer.phrase_threshold,
        stt._recognizer.non_speaking_duration,
    )

    try:
        stt._calibrated = False
        with patch("jarvis.core.stt.sr.Microphone", return_value=microphone):
            with patch.object(stt._recognizer, "adjust_for_ambient_noise"):
                stt.calibrate_ambient()

        assert stt._recognizer.dynamic_energy_threshold is True
        assert stt._recognizer.dynamic_energy_adjustment_damping == 0.15
        assert stt._recognizer.dynamic_energy_ratio == 1.5
        assert stt._recognizer.pause_threshold == 1.2
        assert stt._recognizer.phrase_threshold == 0.3
        assert stt._recognizer.non_speaking_duration == 0.8
    finally:
        stt._calibrated = old_calibrated
        (
            stt._recognizer.dynamic_energy_threshold,
            stt._recognizer.dynamic_energy_adjustment_damping,
            stt._recognizer.dynamic_energy_ratio,
            stt._recognizer.pause_threshold,
            stt._recognizer.phrase_threshold,
            stt._recognizer.non_speaking_duration,
        ) = old_settings


def test_transcribe_audio_skips_transcription_when_vad_finds_no_speech():
    from jarvis.core import stt

    audio = object()
    raw = np.array([0.1], dtype=np.float32)
    cleaned = np.array([0.2], dtype=np.float32)
    order: list[str] = []

    with patch("jarvis.core.stt._audio_to_numpy", side_effect=lambda a: order.append("raw_audio") or raw):
        with patch("jarvis.core.stt.preprocess_audio", side_effect=lambda a: order.append("noise_reduction") or cleaned):
            with patch("jarvis.core.stt.contains_speech", side_effect=lambda a: order.append("vad") or False):
                with patch("jarvis.core.stt._transcribe_groq") as mock_groq:
                    with patch("jarvis.core.stt.local_whisper_transcribe") as mock_local:
                        result = stt._transcribe_audio(audio)

    assert result == ""
    assert order == ["raw_audio", "noise_reduction", "vad"]
    mock_groq.assert_not_called()
    mock_local.assert_not_called()


def test_transcribe_audio_pipeline_order_prefers_groq_before_fallbacks():
    from jarvis.core import stt

    audio = object()
    raw = np.array([0.1], dtype=np.float32)
    cleaned = np.array([0.2], dtype=np.float32)
    order: list[str] = []

    with patch("jarvis.core.stt._audio_to_numpy", side_effect=lambda a: order.append("raw_audio") or raw):
        with patch("jarvis.core.stt.preprocess_audio", side_effect=lambda a: order.append("noise_reduction") or cleaned):
            with patch("jarvis.core.stt.contains_speech", side_effect=lambda a: order.append("vad") or True):
                with patch("jarvis.core.stt._groq_ready.wait", return_value=True):
                    with patch("jarvis.core.stt._groq_client", object()):
                        with patch("jarvis.core.stt._transcribe_groq", side_effect=lambda a: order.append("groq") or "open browser"):
                            with patch("jarvis.core.stt.local_whisper_transcribe") as mock_local:
                                result = stt._transcribe_audio(audio)

    assert result == "open browser"
    assert order == ["raw_audio", "noise_reduction", "vad", "groq"]
    mock_local.assert_not_called()


def test_transcribe_audio_retries_groq_then_falls_back_to_local_whisper():
    from jarvis.core import stt

    audio = object()
    raw = np.array([0.1], dtype=np.float32)
    cleaned = np.array([0.2], dtype=np.float32)
    order: list[str] = []

    def groq_side_effect(_audio: np.ndarray) -> str:
        order.append("groq")
        return ""

    def local_side_effect(_audio: np.ndarray) -> str:
        order.append("local_whisper")
        return "Hitler Hitler"

    with patch("jarvis.core.stt._audio_to_numpy", side_effect=lambda a: order.append("raw_audio") or raw):
        with patch("jarvis.core.stt.preprocess_audio", side_effect=lambda a: order.append("noise_reduction") or cleaned):
            with patch("jarvis.core.stt.contains_speech", side_effect=lambda a: order.append("vad") or True):
                with patch("jarvis.core.stt._groq_ready.wait", return_value=True):
                    with patch("jarvis.core.stt._groq_client", object()):
                        with patch("jarvis.core.stt._transcribe_groq", side_effect=groq_side_effect):
                            with patch("jarvis.core.stt.local_whisper_transcribe", side_effect=local_side_effect):
                                with patch("jarvis.core.stt.time.sleep") as mock_sleep:
                                    result = stt._transcribe_audio(audio)

    assert result == "Hitler Hitler"
    assert order == [
        "raw_audio",
        "noise_reduction",
        "vad",
        "groq",
        "groq",
        "groq",
        "local_whisper",
    ]
    assert mock_sleep.call_args_list == [call(0.4), call(0.4)]


def test_validate_input_allows_short_repeated_phrases():
    from jarvis.core import stt

    assert stt.validate_input("Hitler Hitler") == (True, "ok")
