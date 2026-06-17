"""
Tests for main loop voice session helpers.
"""
from __future__ import annotations

from unittest.mock import patch


class TestMainSessionHelpers:
    def test_activate_voice_session_acknowledges_after_interruption(self):
        from jarvis import main

        main._SHUTDOWN_EVENT.clear()
        main.state.interrupt_event.clear()
        main.voice_session.mark_interrupted()

        with patch("jarvis.main.wait_for_wake_word") as mock_wait:
            with patch("jarvis.main.speak") as mock_speak:
                activated = main._activate_voice_session("Sir", wake_enabled=True)

        assert activated is True
        mock_wait.assert_called_once()
        mock_speak.assert_called_once_with("Yes, Sir.")
        assert main.state.interrupt_event.is_set() is False
        assert main.voice_session.snapshot().phase == main.SessionPhase.FOLLOW_UP

    def test_run_followup_session_sleeps_after_empty_limit(self):
        from jarvis import main

        main._SHUTDOWN_EVENT.clear()
        main.voice_session.mark_awake()

        with patch("jarvis.main.listen", side_effect=["", ""]):
            main._run_followup_session("Sir", [])

        snapshot = main.voice_session.snapshot()
        assert snapshot.phase == main.SessionPhase.SLEEPING
        assert snapshot.empty_count == 0

    def test_run_followup_session_rejects_invalid_input_without_ai(self):
        from jarvis import main

        main._SHUTDOWN_EVENT.clear()
        main.voice_session.mark_awake()

        with patch("jarvis.main.listen", side_effect=["noise", "", ""]):
            with patch("jarvis.main.validate_input", return_value=(False, "noise")):
                with patch("jarvis.main._process_command") as mock_process:
                    main._run_followup_session("Sir", [])

        mock_process.assert_not_called()
        assert main.voice_session.snapshot().phase == main.SessionPhase.SLEEPING

    def test_run_followup_session_acknowledges_pending_interruption(self):
        from jarvis import main

        main._SHUTDOWN_EVENT.clear()
        main.state.interrupt_event.clear()
        main.voice_session.mark_awake()

        def fake_process(_user_input, _user_name, _instances):
            main.state.interrupt_event.set()
            main.voice_session.mark_interrupted()
            return True

        with patch("jarvis.main.listen", side_effect=["tell me something", "", ""]):
            with patch("jarvis.main.validate_input", return_value=(True, "ok")):
                with patch("jarvis.main._process_command", side_effect=fake_process) as mock_process:
                    with patch("jarvis.main.speak") as mock_speak:
                        main._run_followup_session("Sir", [])

        mock_process.assert_called_once()
        mock_speak.assert_called_once_with("Yes, Sir.")
        assert main.state.interrupt_event.is_set() is False
        assert main.voice_session.snapshot().phase == main.SessionPhase.SLEEPING
