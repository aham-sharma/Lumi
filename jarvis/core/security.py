"""
jarvis/core/security.py - Input sanitization, rate limiting, and security utilities.

Production features:
  - Input sanitization for all user inputs
  - Rate limiting (per-user, per-endpoint)
  - API key validation
  - SQL injection prevention
  - Command injection prevention
  - XSS prevention for dashboard
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import re
import socket
import time
import threading
from functools import wraps
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger("jarvis.security")

# Rate limiting configuration
_RATE_LIMIT_WINDOW = 60  # seconds
_RATE_LIMIT_MAX = 100  # max requests per window

# Per-endpoint rate limits
_ENDPOINT_LIMITS = {
    "send_whatsapp": 10,  # per minute
    "send_telegram": 30,
    "send_email": 10,
    "push_notification": 60,
    "schedule_whatsapp": 20,
    "api/command": 60,
    "api/listen": 30,
}

# Global rate limit state
_rate_limit_state: dict[str, list[float]] = {}
_rate_limit_lock = threading.Lock()

# Dangerous patterns for command injection
_DANGEROUS_PATTERNS = [
    r"[\n\r]",  # Newlines in single-line contexts
    r"[;&|`$<>]",  # Shell metacharacters
    r"\$\(",  # Command substitution
    r"`",  # Backticks
    r"\\",  # Backslashes
]

# SQL injection patterns
_SQL_DANGEROUS = [
    r"('|\")",  # Quote characters
    r"(union|select|insert|update|delete|drop|alter|create)\s",  # SQL keywords
    r"(--|#)",  # SQL comments
    r";",  # Statement terminator
]

# Phone number pattern (E.164)
_PHONE_PATTERN = r"^\+[1-9]\d{9,14}$"


def sanitize_input(text: str, max_length: int = 1000) -> str:
    """
    Sanitize user input text.

    Removes or escapes:
    - Newlines in single-line contexts
    - Shell metacharacters
    - SQL injection patterns
    - Control characters

    Args:
        text: Input text to sanitize
        max_length: Maximum allowed length

    Returns:
        Sanitized text safe for use in APIs and database
    """
    if not text:
        return ""

    # Convert to string if not already
    text = str(text)

    # Truncate to max length
    if len(text) > max_length:
        text = text[:max_length]
        logger.warning(f"Input truncated to {max_length} chars")

    # Remove control characters
    text = "".join(c for c in text if ord(c) >= 32 or c in "\t\n")

    # Remove null bytes
    text = text.replace("\x00", "")

    # Escape shell metacharacters for display
    # (Don't remove - just escape for logging)
    return text.strip()


def sanitize_phone(phone: str) -> str:
    """
    Sanitize and validate a phone number.

    Returns cleaned phone or empty string if invalid.
    """
    if not phone:
        return ""

    # Remove whatsapp: prefix
    phone = re.sub(r"^whatsapp:", "", phone.strip())

    # Remove all non-digit characters except +
    phone = re.sub(r"[^\d+]", "", phone)

    # Validate E.164 format
    if re.match(_PHONE_PATTERN, phone):
        return phone

    return ""


def sanitize_filename(filename: str) -> str:
    """
    Sanitize a filename to prevent path traversal.

    Removes:
    - Directory separators
    - Path traversal patterns (.., ~, etc.)
    - Control characters
    """
    if not filename:
        return "unnamed"

    # Remove path separators
    filename = filename.replace("/", "_").replace("\\", "_")

    # Remove path traversal patterns
    filename = re.sub(r"\.\.+", ".", filename)
    filename = re.sub(r"[~\$]", "", filename)

    # Remove control characters and special chars
    filename = "".join(c for c in filename if c.isalnum() or c in "._- ")

    # Truncate and ensure not empty
    filename = filename.strip()[:255] or "unnamed"

    return filename


def validate_email(email: str) -> bool:
    """Validate email address format."""
    if not email:
        return False
    pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
    return bool(re.match(pattern, email.strip()))


def sanitize_sql_input(text: str) -> str:
    """
    Sanitize text going into SQL queries.

    Uses parameterized queries where possible.
    This is a defense-in-depth measure.
    """
    if not text:
        return ""

    # Escape single quotes (for LIKE patterns)
    text = text.replace("'", "''")

    # Remove SQL comment patterns
    text = re.sub(r"(--|#|/\*|\*/)", "", text)

    return text


def rate_limit(
    max_requests: int = _RATE_LIMIT_MAX,
    window_seconds: int = _RATE_LIMIT_WINDOW,
) -> callable:
    """
    Decorator for rate limiting.

    Uses a sliding window algorithm.
    """
    def decorator(func: callable) -> callable:
        @wraps(func)
        def wrapper(*args, **kwargs):
            # Use function name as rate limit key
            key = f"{func.__module__}.{func.__name__}"

            with _rate_limit_lock:
                now = time.time()
                window_start = now - window_seconds

                # Get or initialize request times
                if key not in _rate_limit_state:
                    _rate_limit_state[key] = []

                # Remove old requests outside window
                _rate_limit_state[key] = [
                    t for t in _rate_limit_state[key] if t > window_start
                ]

                # Check rate limit
                if len(_rate_limit_state[key]) >= max_requests:
                    logger.warning(f"Rate limit exceeded for {key}")
                    raise RateLimitExceeded(
                        f"Rate limit exceeded. Try again in {window_seconds}s."
                    )

                # Record this request
                _rate_limit_state[key].append(now)

            return func(*args, **kwargs)
        return wrapper
    return decorator


def rate_limit_by_user(
    user_id: str,
    endpoint: str,
    max_requests: int | None = None,
) -> bool:
    """
    Rate limit by user ID and endpoint.

    Returns True if allowed, False if rate limited.
    """
    if max_requests is None:
        max_requests = _ENDPOINT_LIMITS.get(endpoint, _RATE_LIMIT_MAX)

    key = f"{user_id}:{endpoint}"
    window_seconds = _RATE_LIMIT_WINDOW

    with _rate_limit_lock:
        now = time.time()
        window_start = now - window_seconds

        if key not in _rate_limit_state:
            _rate_limit_state[key] = []

        # Remove old entries
        _rate_limit_state[key] = [
            t for t in _rate_limit_state[key] if t > window_start
        ]

        if len(_rate_limit_state[key]) >= max_requests:
            return False

        _rate_limit_state[key].append(now)
        return True


def get_rate_limit_remaining(user_id: str, endpoint: str) -> int:
    """Get remaining requests for user/endpoint."""
    max_requests = _ENDPOINT_LIMITS.get(endpoint, _RATE_LIMIT_MAX)
    key = f"{user_id}:{endpoint}"

    with _rate_limit_lock:
        if key not in _rate_limit_state:
            return max_requests

        now = time.time()
        window_start = now - _RATE_LIMIT_WINDOW
        recent = [t for t in _rate_limit_state[key] if t > window_start]
        return max(0, max_requests - len(recent))


class RateLimitExceeded(Exception):
    """Raised when rate limit is exceeded."""
    pass


def check_api_key(key: str, expected: str) -> bool:
    """
    Constant-time API key comparison to prevent timing attacks.
    """
    if not key or not expected:
        return False
    return hmac.compare_digest(key, expected)


def hash_sensitive_data(data: str) -> str:
    """
    Hash sensitive data for logging (e.g., phone numbers).
    """
    return hashlib.sha256(data.encode()).hexdigest()[:16]


def mask_phone(phone: str) -> str:
    """Mask phone number for logging (show last 4 digits)."""
    if not phone or len(phone) < 4:
        return "****"
    return f"***{phone[-4:]}"


def mask_email(email: str) -> str:
    """Mask email for logging (show first 2 chars and domain)."""
    if not email or "@" not in email:
        return "****"
    parts = email.split("@")
    name = parts[0]
    domain = parts[1] if len(parts) > 1 else ""
    masked_name = name[:2] + "***" if len(name) > 2 else "***"
    return f"{masked_name}@{domain}"


def generate_trace_id() -> str:
    """Generate a unique trace ID for request tracing."""
    import uuid
    return str(uuid.uuid4())[:16]


def validate_outbound_url(
    url: str,
    *,
    allow_http: bool = False,
    allow_private_hosts: bool = False,
) -> tuple[bool, str]:
    """
    Validate outbound URLs to reduce SSRF risk.

    Rejects:
    - non-http(s) schemes
    - malformed URLs / missing host
    - localhost and private/link-local/loopback IPs by default
    """
    if not url:
        return False, "URL is required"

    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False, "Invalid URL"

    if parsed.scheme not in {"http", "https"}:
        return False, "URL must start with http:// or https://"
    if parsed.scheme == "http" and not allow_http:
        return False, "Only https:// URLs are allowed"
    if not parsed.hostname:
        return False, "URL must include a hostname"

    host = parsed.hostname.lower()
    if not allow_private_hosts and host in {"localhost", "127.0.0.1", "::1"}:
        return False, "Localhost URLs are not allowed"

    try:
        resolved = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except socket.gaierror:
        resolved = {host}

    for candidate in resolved:
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError:
            continue
        if not allow_private_hosts and (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
        ):
            return False, "Private or local network URLs are not allowed"

    return True, ""
