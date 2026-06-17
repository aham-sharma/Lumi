"""
Unit tests for jarvis.core.security module.
"""
import pytest

from jarvis.core.security import (
    sanitize_input,
    sanitize_phone,
    sanitize_filename,
    validate_email,
    validate_outbound_url,
    rate_limit,
    RateLimitExceeded,
    mask_phone,
    mask_email,
    hash_sensitive_data,
    generate_trace_id,
)


class TestSanitizeInput:
    """Tests for sanitize_input function."""

    def test_empty_input(self):
        assert sanitize_input("") == ""
        assert sanitize_input(None) == ""

    def test_normal_input(self):
        assert sanitize_input("hello world") == "hello world"

    def test_trims_whitespace(self):
        assert sanitize_input("  hello  ") == "hello"

    def test_removes_control_characters(self):
        assert sanitize_input("hello\x00world") == "helloworld"
        assert sanitize_input("hello\x1fworld") == "helloworld"

    def test_truncates_long_input(self):
        long_text = "a" * 2000
        result = sanitize_input(long_text, max_length=100)
        assert len(result) == 100

    def test_removes_newlines(self):
        # Newlines should be preserved but leading/trailing removed
        assert sanitize_input("hello\nworld") == "hello\nworld"


class TestSanitizePhone:
    """Tests for sanitize_phone function."""

    def test_empty_phone(self):
        assert sanitize_phone("") == ""

    def test_valid_e164(self):
        assert sanitize_phone("+14155238886") == "+14155238886"

    def test_with_whatsapp_prefix(self):
        assert sanitize_phone("whatsapp:+14155238886") == "+14155238886"

    def test_invalid_phone(self):
        assert sanitize_phone("123456") == ""
        assert sanitize_phone("invalid") == ""
        assert sanitize_phone("+123") == ""  # Too short


class TestSanitizeFilename:
    """Tests for sanitize_filename function."""

    def test_normal_filename(self):
        assert sanitize_filename("document.pdf") == "document.pdf"

    def test_removes_path_separators(self):
        assert sanitize_filename("path/to/file.txt") == "path_to_file.txt"
        assert sanitize_filename("path\\to\\file.txt") == "path_to_file.txt"

    def test_removes_path_traversal(self):
        assert sanitize_filename("../../../etc/passwd") == "._._._etc_passwd"

    def test_empty_filename(self):
        assert sanitize_filename("") == "unnamed"
        assert sanitize_filename("   ") == "unnamed"

    def test_truncates_long_filename(self):
        long_name = "a" * 300 + ".txt"
        result = sanitize_filename(long_name)
        assert len(result) <= 255


class TestValidateEmail:
    """Tests for validate_email function."""

    def test_valid_emails(self):
        assert validate_email("test@example.com") is True
        assert validate_email("user.name@domain.co.uk") is True
        assert validate_email("user+tag@gmail.com") is True

    def test_invalid_emails(self):
        assert validate_email("") is False
        assert validate_email("invalid") is False
        assert validate_email("@example.com") is False
        assert validate_email("test@") is False


class TestRateLimit:
    """Tests for rate_limit decorator."""

    def test_allows_within_limit(self):
        @rate_limit(max_requests=5, window_seconds=60)
        def test_func():
            return "success"

        # Should succeed 5 times
        for _ in range(5):
            assert test_func() == "success"

    def test_blocks_over_limit(self):
        import time

        @rate_limit(max_requests=2, window_seconds=1)
        def limited_func():
            return "success"

        # Should succeed 2 times
        assert limited_func() == "success"
        assert limited_func() == "success"

        # Third should raise
        with pytest.raises(RateLimitExceeded):
            limited_func()


class TestMaskFunctions:
    """Tests for masking functions."""

    def test_mask_phone(self):
        assert mask_phone("+14155238886") == "***8886"
        assert mask_phone("123") == "****"
        assert mask_phone("") == "****"

    def test_mask_email(self):
        assert mask_email("test@example.com") == "te***@example.com"
        assert mask_email("ab@domain.org") == "***@domain.org"

    def test_hash_sensitive_data(self):
        hash1 = hash_sensitive_data("secret123")
        hash2 = hash_sensitive_data("secret123")
        assert hash1 == hash2  # Same input = same hash
        assert hash1 != hash_sensitive_data("different")
        assert len(hash1) == 16  # Truncated to 16 chars


class TestGenerateTraceId:
    """Tests for trace ID generation."""

    def test_unique_ids(self):
        ids = [generate_trace_id() for _ in range(100)]
        assert len(set(ids)) == 100  # All unique

    def test_id_format(self):
        trace_id = generate_trace_id()
        assert len(trace_id) <= 16
        assert trace_id.isalnum() or "-" in trace_id or "_" in trace_id


class TestValidateOutboundUrl:
    def test_allows_https_public_url(self):
        ok, error = validate_outbound_url("https://example.com/webhook")
        assert ok is True
        assert error == ""

    def test_blocks_http_by_default(self):
        ok, error = validate_outbound_url("http://example.com/webhook")
        assert ok is False
        assert "https" in error.lower()

    def test_blocks_localhost(self):
        ok, error = validate_outbound_url("https://localhost/test")
        assert ok is False
        assert "localhost" in error.lower() or "local" in error.lower()
