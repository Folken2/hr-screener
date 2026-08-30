"""Guards the App config that run_adk.py builds at boot.

A malformed config here is a crash on startup, not a degraded feature —
these run without a model, a key, or a network call.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.harness import AgentHarness  # noqa: E402


class TestCompactionConfig:
    def test_builds_without_raising(self):
        """ADK validates trigger pairs in a model_validator: an incomplete
        pair raises at construction and takes the whole server down."""
        AgentHarness.get("test-app").compaction_config

    def test_sets_the_token_threshold_pair_together(self):
        cfg = AgentHarness.get("test-app").compaction_config

        assert (cfg.token_threshold is None) == (cfg.event_retention_size is None)

    def test_sets_the_sliding_window_pair_together(self):
        cfg = AgentHarness.get("test-app").compaction_config

        assert (cfg.compaction_interval is None) == (cfg.overlap_size is None)
