"""Credential comparison helpers.

Shared by the API-key middleware and the voice WebSocket handshake, both of
which compare a caller-supplied header against a configured secret.
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Optional


def constant_time_equals(provided: Optional[str], expected: Optional[str]) -> bool:
    """Compare two secrets without leaking their length or content via timing.

    ``secrets.compare_digest`` raises ``TypeError`` on a ``str`` containing
    non-ASCII characters, so passing a header straight into it turns a hostile
    request into a 500 instead of a 401. Hashing both sides first sidesteps
    that: the digests are fixed-length bytes, always comparable, and the
    comparison stays constant time.
    """
    if not provided or not expected:
        return False
    provided_digest = hashlib.sha256(provided.encode("utf-8")).digest()
    expected_digest = hashlib.sha256(expected.encode("utf-8")).digest()
    return hmac.compare_digest(provided_digest, expected_digest)
