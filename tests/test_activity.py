"""
Tests for activity logging.
"""
from __future__ import annotations


def test_log_activity_records_entry():
    from jarvis.core.activity import get_activity, log_activity

    log_activity("action", "completed", "save_note", "Saved note.")
    entries = get_activity(limit=1)

    assert entries[0]["title"] == "save_note"
    assert entries[0]["status"] == "completed"
