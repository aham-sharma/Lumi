"""
jarvis/core/session.py - Explicit voice session state management.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum


class SessionPhase(str, Enum):
    SLEEPING = "sleeping"
    WAITING_WAKE = "waiting_wake"
    ACKNOWLEDGING = "acknowledging"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    FOLLOW_UP = "follow_up"
    INTERRUPTED = "interrupted"
    SHUTTING_DOWN = "shutting_down"


@dataclass(frozen=True)
class SessionSnapshot:
    phase: SessionPhase
    empty_count: int
    wake_interrupted: bool
    resume_phase: SessionPhase


class VoiceSession:
    def __init__(self):
        self._lock = threading.Lock()
        self._phase = SessionPhase.SLEEPING
        self._empty_count = 0
        self._wake_interrupted = False
        self._resume_phase = SessionPhase.SLEEPING

    def snapshot(self) -> SessionSnapshot:
        with self._lock:
            return SessionSnapshot(
                phase=self._phase,
                empty_count=self._empty_count,
                wake_interrupted=self._wake_interrupted,
                resume_phase=self._resume_phase,
            )

    def set_phase(self, phase: SessionPhase) -> None:
        with self._lock:
            self._phase = phase

    def mark_sleeping(self) -> None:
        with self._lock:
            self._phase = SessionPhase.SLEEPING
            self._empty_count = 0
            self._wake_interrupted = False

    def mark_waiting_for_wake(self) -> None:
        with self._lock:
            self._phase = SessionPhase.WAITING_WAKE
            self._empty_count = 0

    def mark_awake(self, interrupted: bool = False) -> None:
        with self._lock:
            self._phase = SessionPhase.INTERRUPTED if interrupted else SessionPhase.FOLLOW_UP
            self._empty_count = 0
            self._wake_interrupted = interrupted

    def mark_listening(self) -> None:
        with self._lock:
            self._phase = SessionPhase.LISTENING

    def mark_processing(self) -> None:
        with self._lock:
            self._phase = SessionPhase.PROCESSING

    def mark_interrupted(self) -> None:
        with self._lock:
            self._phase = SessionPhase.INTERRUPTED
            self._empty_count = 0
            self._wake_interrupted = True

    def consume_interruption(self) -> bool:
        with self._lock:
            interrupted = self._wake_interrupted
            self._wake_interrupted = False
            if interrupted and self._phase == SessionPhase.INTERRUPTED:
                self._phase = SessionPhase.FOLLOW_UP
            return interrupted

    def begin_speaking(self) -> None:
        with self._lock:
            if self._phase != SessionPhase.SPEAKING:
                self._resume_phase = self._phase
            self._phase = SessionPhase.SPEAKING

    def finish_speaking(self) -> None:
        with self._lock:
            if self._phase == SessionPhase.SPEAKING:
                self._phase = self._resume_phase

    def reset_follow_up(self) -> None:
        with self._lock:
            self._empty_count = 0
            self._phase = SessionPhase.FOLLOW_UP

    def record_empty_input(self, limit: int) -> bool:
        with self._lock:
            self._empty_count += 1
            self._phase = SessionPhase.FOLLOW_UP
            return self._empty_count >= limit

    def mark_shutting_down(self) -> None:
        with self._lock:
            self._phase = SessionPhase.SHUTTING_DOWN


voice_session = VoiceSession()
