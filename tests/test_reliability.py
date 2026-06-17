"""
Tests for shared reliability helpers.
"""
from __future__ import annotations

import time


def test_circuit_breaker_opens_and_recovers():
    from jarvis.core.reliability import CircuitBreaker

    breaker = CircuitBreaker("test", failure_threshold=2, recovery_timeout=1)
    assert breaker.allow_request() == (True, "")

    breaker.record_failure()
    breaker.record_failure()
    allowed, error = breaker.allow_request()
    assert allowed is False
    assert "remaining" in error

    breaker.last_failure = time.time() - 2
    allowed, error = breaker.allow_request()
    assert allowed is True
    assert breaker.state == "half-open"
