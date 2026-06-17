"""
Tests for explicit voice session state handling.
"""
from __future__ import annotations

from jarvis.core.session import SessionPhase, VoiceSession


class TestVoiceSession:
    def test_consume_interruption_resets_flag_and_phase(self):
        session = VoiceSession()

        session.mark_interrupted()

        assert session.consume_interruption() is True
        snapshot = session.snapshot()
        assert snapshot.phase == SessionPhase.FOLLOW_UP
        assert snapshot.wake_interrupted is False

    def test_record_empty_input_returns_to_sleep_after_limit(self):
        session = VoiceSession()
        session.mark_awake()

        assert session.record_empty_input(2) is False
        assert session.snapshot().phase == SessionPhase.FOLLOW_UP
        assert session.record_empty_input(2) is True

        session.mark_sleeping()
        snapshot = session.snapshot()
        assert snapshot.phase == SessionPhase.SLEEPING
        assert snapshot.empty_count == 0

    def test_speaking_restores_previous_phase(self):
        session = VoiceSession()
        session.mark_processing()

        session.begin_speaking()
        assert session.snapshot().phase == SessionPhase.SPEAKING

        session.finish_speaking()
        assert session.snapshot().phase == SessionPhase.PROCESSING
