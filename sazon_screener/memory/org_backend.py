"""
Optional ADK ``BaseMemoryService`` hook.

The Runner accepts a ``memory_service=...`` — an ADK ``BaseMemoryService``
backed by an embedding-ranked store — and the relevance-preload surface
(``preload.py``) retrieves through it automatically when one is attached.

This agent ships without such a backend: :func:`build_memory_service` always
returns ``None``, which leaves the markdown long-term memory in
``state/memory.py`` as the sole store. The seam is kept so a hosted memory
service can be dropped in later without touching the harness or the runner
wiring, both of which already pass the result through.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

logger = logging.getLogger(__name__)


async def build_memory_service() -> Optional[Any]:
    """Return the ADK memory service to attach to the Runner, or ``None``.

    Always ``None`` today: no external memory backend is configured, so the
    agent uses the markdown memory store. Never raises — callers can wire the
    result straight into ``build_runner(memory_service=...)``.
    """
    return None


__all__ = ["build_memory_service"]
