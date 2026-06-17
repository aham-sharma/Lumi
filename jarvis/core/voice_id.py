"""
jarvis/core/voice_id.py - Voice recognition per user.

Records a voice fingerprint on enrollment and compares incoming
samples to auto-switch user profiles. Not biometric-grade security —
just a convenience feature.

Enroll: "Jarvis, learn my voice" — records 5 samples, saves average.
Match:  On wake word, record 3s of voice, compare against enrolled
        profiles. If confidence > 80%, silently switch user.

Stores profiles in jarvis_voices.json in the user dir.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

logger = logging.getLogger("jarvis.voiceid")

_PROFILES_FILE = Path("~/.jarvis/jarvis_voices.json").expanduser()
VOICE_DIR = Path("~/.jarvis/voices").expanduser()

# Enrollment settings
ENROLLMENT_SAMPLES = 5
ENROLLMENT_DURATION_S = 3  # seconds per sample
MATCH_THRESHOLD = 0.80

# Global fingerprint cache
_profiles: dict[str, dict] = {}
_profiles_lock = threading.Lock()


@dataclass
class VoiceFingerprint:
    """Simple voice fingerprint: avg pitch, speaking rate, energy."""
    avg_pitch: float
    speaking_rate: float
    energy: float


def _ensure_dirs():
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    _profiles_file().parent.mkdir(parents=True, exist_ok=True)


def _profiles_file() -> Path:
    return Path("~/.jarvis/jarvis_voices.json").expanduser()


def _load_profiles() -> dict:
    try:
        if _profiles_file().exists():
            with open(_profiles_file()) as f:
                return json.load(f)
    except Exception as e:
        logger.warning("Could not load voice profiles: %s", e)
    return {}


def _save_profiles(profiles: dict) -> None:
    try:
        _ensure_dirs()
        with open(_profiles_file(), "w") as f:
            json.dump(profiles, f, indent=2)
    except Exception as e:
        logger.error("Could not save voice profiles: %s", e)


def _extract_fingerprint(audio_samples: np.ndarray, sample_rate: int) -> VoiceFingerprint:
    """
    Extract a simple voice fingerprint from audio samples.
    - avg_pitch: dominant frequency via FFT
    - energy: RMS amplitude
    - speaking_rate: zero-crossing rate (proxy)
    """
    if len(audio_samples) < sample_rate:
        return VoiceFingerprint(avg_pitch=0, speaking_rate=0, energy=0)

    # Use only the first channel if stereo
    if audio_samples.ndim > 1:
        audio_samples = audio_samples[:, 0]

    # Normalize
    audio = audio_samples.astype(np.float32)
    if audio.max() > 1:
        audio /= 32768.0

    # Energy (RMS)
    energy = float(np.sqrt(np.mean(audio ** 2)))

    # Zero crossing rate (proxy for speaking rate)
    zcr = float(np.mean(np.abs(np.diff(np.sign(audio)))) / 2)

    # FFT for pitch
    n = len(audio)
    fft = np.abs(np.fft.rfft(audio[: min(n, sample_rate)]))
    freqs = np.fft.rfftfreq(min(n, sample_rate), d=1 / sample_rate)

    # Find dominant frequency in speech band (80-400 Hz)
    speech_mask = (freqs >= 80) & (freqs <= 400)
    if fft[speech_mask].max() > 0:
        dominant_idx = fft[speech_mask].argmax()
        avg_pitch = float(freqs[speech_mask][dominant_idx])
    else:
        avg_pitch = 0.0

    return VoiceFingerprint(avg_pitch=avg_pitch, speaking_rate=zcr, energy=energy)


def _compare_fingerprints(a: VoiceFingerprint, b: VoiceFingerprint) -> float:
    """
    Compare two fingerprints, returning a 0-1 confidence score.
    1.0 = identical, 0.0 = completely different.
    """
    if a.energy < 0.01 and b.energy < 0.01:
        return 0.0

    # Pitch similarity (within ±20 Hz = perfect)
    pitch_diff = abs(a.avg_pitch - b.avg_pitch)
    pitch_score = max(0, 1 - pitch_diff / 50)

    # Energy similarity (log scale)
    if a.energy > 0 and b.energy > 0:
        energy_ratio = min(a.energy, b.energy) / max(a.energy, b.energy)
    else:
        energy_ratio = 0

    # Speaking rate similarity
    rate_diff = abs(a.speaking_rate - b.speaking_rate)
    rate_score = max(0, 1 - rate_diff * 10)

    return (pitch_score * 0.5 + energy_ratio * 0.3 + rate_score * 0.2)


def enroll_user(user_name: str, audio_samples: list[np.ndarray], sample_rate: int) -> str:
    """
    Save a voice fingerprint for user_name from a list of audio samples.
    Called after recording multiple enrollment samples.
    """
    global _profiles

    fingerprints = [_extract_fingerprint(s, sample_rate) for s in audio_samples]
    avg_fp = VoiceFingerprint(
        avg_pitch=np.mean([f.avg_pitch for f in fingerprints]),
        speaking_rate=np.mean([f.speaking_rate for f in fingerprints]),
        energy=np.mean([f.energy for f in fingerprints]),
    )

    with _profiles_lock:
        _profiles = _load_profiles()
        _profiles[user_name] = {
            "avg_pitch": float(avg_fp.avg_pitch),
            "speaking_rate": float(avg_fp.speaking_rate),
            "energy": float(avg_fp.energy),
        }
        _save_profiles(_profiles)

    logger.info("Voice enrolled for user: %s", user_name)
    return f"Voice enrolled for {user_name}."


def identify_user(audio_sample: np.ndarray, sample_rate: int) -> str | None:
    """
    Compare audio sample against enrolled profiles.
    Returns user_name if confidence > MATCH_THRESHOLD, else None.
    """
    global _profiles
    if not _profiles:
        with _profiles_lock:
            _profiles = _load_profiles()
        if not _profiles:
            return None

    sample_fp = _extract_fingerprint(audio_sample, sample_rate)

    best_user: str | None = None
    best_confidence = 0.0

    for name, fp_data in _profiles.items():
        stored_fp = VoiceFingerprint(
            avg_pitch=fp_data["avg_pitch"],
            speaking_rate=fp_data["speaking_rate"],
            energy=fp_data["energy"],
        )
        confidence = _compare_fingerprints(sample_fp, stored_fp)
        if confidence > best_confidence:
            best_confidence = confidence
            best_user = name

    if best_confidence >= MATCH_THRESHOLD:
        logger.info("Voice identified: %s (confidence %.2f)", best_user, best_confidence)
        return best_user

    return None


def is_user_enrolled(user_name: str) -> bool:
    """Check if a user has a voice profile."""
    global _profiles
    if not _profiles:
        with _profiles_lock:
            _profiles = _load_profiles()
    return user_name in _profiles


def list_enrolled_users() -> list[str]:
    """Return list of enrolled user names."""
    global _profiles
    if not _profiles:
        with _profiles_lock:
            _profiles = _load_profiles()
    return list(_profiles.keys())
