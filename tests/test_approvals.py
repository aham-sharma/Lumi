"""
Tests for approval queue behavior.
"""
from __future__ import annotations


def test_enqueue_and_approve_request_executes_callback():
    from jarvis.core.approvals import approve_request, enqueue_approval, list_approvals

    request_id = enqueue_approval("send_email", "send an email", lambda: "done")

    items = list_approvals()
    assert any(item["id"] == request_id for item in items)
    assert approve_request(request_id) == "done"


def test_reject_request_removes_item():
    from jarvis.core.approvals import enqueue_approval, list_approvals, reject_request

    request_id = enqueue_approval("send_webhook", "send webhook", lambda: "done")
    message = reject_request(request_id)

    assert "Rejected approval" in message
    assert all(item["id"] != request_id for item in list_approvals())


def test_register_handler_executes_payload():
    from jarvis.core import approvals

    approvals.register_approval_handler("test_action", lambda payload: f"ok:{payload['value']}")
    request_id = approvals.enqueue_approval("test_action", "preview", payload={"value": "x"})

    assert approvals.approve_request(request_id) == "ok:x"
