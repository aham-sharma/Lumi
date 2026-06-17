"""
jarvis/core/mood.py - Simple keyword-based mood detection for Jarvis.

detect_mood(text) -> "neutral" | "frustrated" | "happy" | "tired" | "urgent"

Rules:
  frustrated  — "why won't", "still not", "again", "ugh", "come on",
                "broken", multiple "!!", all-caps words
  happy       — "thanks", "great", "awesome", "love it", "perfect", "amazing"
  tired       — "tired", "exhausted", "sleepy", "long day"
  urgent      — "hurry", "quick", "fast", "asap", "now", "emergency"

No external dependencies — pure keyword and pattern matching.
"""
from __future__ import annotations
import re


def detect_mood(text: str) -> str:
    """
    Detect the user's mood from their input text.
    Returns one of: "neutral", "frustrated", "happy", "tired", "urgent".
    """
    lower = text.lower()
    original = text  # preserve original for all-caps detection

    # ── Frustrated ──────────────────────────────────────────────────────────────
    frustrated_signals = [
        "why won't", "why does it always", "still not", "it's still",
        "again", "this again", "ugh", "ughh", "uggh",
        "come on", "c'mon", "this is ridiculous",
        "broken", "won't work", "not working", "doesn't work",
        "this is stupid",
    ]
    for sig in frustrated_signals:
        if sig in lower:
            return "frustrated"

    # Multiple exclamation marks
    if lower.count("!") >= 2:
        return "frustrated"

    # All-caps words (excluding short common ones and tech acronyms)
    words = re.findall(r'\b[A-Z]{2,}\b', original)
    # FIX: Expanded noise set with tech acronyms to prevent false positives
    noise = {
        "YOU", "THE", "AND", "FOR", "ARE", "BUT", "NOT", "YES", "NOW",
        "JUST", "ALL", "CAN", "HAS", "HAD", "WAS", "WER",
        # Tech acronyms that Whisper commonly capitalizes
        "HTML", "CSS", "API", "URL", "SQL", "GPU", "CPU", "RAM", "USB",
        "SSD", "HDD", "LED", "SPI", "I2C", "GPIO", "HDMI", "ALSA",
        "TTS", "STT", "AI", "ML", "NLP", "JS", "TS", "OS", "IP",
        "HTTP", "HTTPS", "SSH", "FTP", "DNS", "TCP", "UDP", "JSON",
        "PDF", "PNG", "JPG", "GIF", "MP3", "MP4", "WAV", "ONNX",
        "IDE", "CLI", "GUI", "SDK", "NPM", "PIP", "GIT", "PR",
    }
    if any(w not in noise for w in words):
        return "frustrated"

    # ── Happy ──────────────────────────────────────────────────────────────────
    happy_signals = [
        "thanks", "thank you", "thx", "ty",
        "great", "great job",
        "awesome", "amazing", "fantastic",
        "love it", "love that", "i love",
        "perfect", "perfecto",
        "nice one", "brilliant",
        "well done",
        # FIX: Removed standalone "nice" — too broad ("make it nice" triggered happy)
    ]
    for sig in happy_signals:
        if sig in lower:
            return "happy"

    # ── Tired ──────────────────────────────────────────────────────────────────
    tired_signals = ["tired", "exhausted", "sleepy", "long day", "dead tired", "so tired", "really tired"]
    for sig in tired_signals:
        if sig in lower:
            return "tired"

    # ── Urgent ─────────────────────────────────────────────────────────────────
    urgent_signals = [
        "hurry", "hurry up", "quick", "fast", "asap",
        "right now", "right away", "immediately",
        "emergency", "urgent", "critical",
        "now now", "asap please",
    ]
    for sig in urgent_signals:
        if sig in lower:
            return "urgent"

    return "neutral"


def mood_tone_adjustment(mood: str) -> str:
    """
    Return a short tone-prompt to append to the system prompt
    based on detected mood.
    """
    if mood == "frustrated":
        return (
            "User mood: frustrated — be extra patient and reassuring. "
            "Don't over-explain. Be direct, calm, and acknowledge their frustration. "
            "Skip pleasantries and get to the point."
        )
    if mood == "happy":
        return (
            "User mood: happy — match that energy! "
            "A little warmth and enthusiasm back is perfect right now."
        )
    if mood == "tired":
        return (
            "User mood: tired — be calm, gentle, and brief. "
            "Don't overwhelm them with details. Give them what they need and let them rest."
        )
    if mood == "urgent":
        return (
            "User mood: urgent — skip all pleasantries and act immediately. "
            "Give the fastest, most direct answer possible. No jokes right now."
        )
    return ""  # neutral — no adjustment needed


# Alias for use in ai.py
get_mood_guidance = mood_tone_adjustment
