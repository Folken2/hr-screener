"""Constant-time token comparison used by the API-key middleware and the
voice WebSocket handshake. Both receive attacker-controlled header values."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.utils.auth import constant_time_equals  # noqa: E402


class TestConstantTimeEquals:
    def test_matching_tokens_compare_equal(self):
        assert constant_time_equals("s3cret", "s3cret") is True

    def test_differing_tokens_compare_unequal(self):
        assert constant_time_equals("wrong", "s3cret") is False

    def test_non_ascii_token_is_rejected_not_raised(self):
        """secrets.compare_digest raises TypeError on non-ASCII str, which
        turns a hostile header into a 500 instead of a 401."""
        assert constant_time_equals("ü-not-a-token", "s3cret") is False

    def test_non_ascii_on_both_sides_still_compares(self):
        assert constant_time_equals("clavé", "clavé") is True

    def test_empty_token_is_rejected(self):
        assert constant_time_equals("", "s3cret") is False

    def test_none_token_is_rejected(self):
        assert constant_time_equals(None, "s3cret") is False
