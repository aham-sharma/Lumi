"""
jarvis/core/reliability.py - Shared reliability helpers.
"""
from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger("jarvis.reliability")


class CircuitBreaker:
    """Simple thread-safe circuit breaker."""

    def __init__(self, name: str, failure_threshold: int = 5, recovery_timeout: int = 60):
        self.name = name
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.state = "closed"
        self.failure_count = 0
        self.last_failure = 0.0
        self._lock = threading.Lock()

    def allow_request(self) -> tuple[bool, str]:
        with self._lock:
            if self.state == "open":
                elapsed = time.time() - self.last_failure
                if elapsed > self.recovery_timeout:
                    self.state = "half-open"
                    self.failure_count = 0
                    logger.info("%s circuit breaker: half-open, testing...", self.name)
                else:
                    remaining = int(self.recovery_timeout - elapsed)
                    return False, f"{self.name} temporarily unavailable (circuit open, {remaining}s remaining)"
        return True, ""

    def record_success(self) -> None:
        with self._lock:
            self.state = "closed"
            self.failure_count = 0

    def record_failure(self) -> None:
        with self._lock:
            self.failure_count += 1
            self.last_failure = time.time()
            if self.failure_count >= self.failure_threshold:
                self.state = "open"
                logger.warning(
                    "%s circuit breaker: OPENED after %d failures",
                    self.name,
                    self.failure_count,
                )
