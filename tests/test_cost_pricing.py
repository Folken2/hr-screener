"""Cost tracking must cover the models this agent actually runs.

A model missing from pricing.json makes `calculate_cost` return None, which
lands in the trace as `cost_usd: null` and silently drops out of the
analytics cost total — no error, no warning, just a zero that looks real.
"""

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.plugins.cost_guard_plugin import (  # noqa: E402
    _load_pricing,
    calculate_cost,
)


@pytest.fixture
def pricing():
    return _load_pricing()


class TestPricingCoverage:
    def test_covers_the_default_fast_model(self, pricing):
        """The model the agent runs on by default must have a price."""
        cost = calculate_cost("google/gemini-3.7-flash", 1000, 100, pricing)
        assert cost is not None, "no pricing entry for the default FAST_MODEL"
        assert cost > 0

    def test_resolves_the_openrouter_prefixed_id(self, pricing):
        """FAST_MODEL is configured as openrouter/google/... — the prefix must strip."""
        assert calculate_cost(
            "openrouter/google/gemini-3.7-flash", 1000, 100, pricing
        ) == calculate_cost("google/gemini-3.7-flash", 1000, 100, pricing)

    def test_prices_match_the_published_per_token_rates(self, pricing):
        """1M prompt tokens at the published $0.75/M, 1M completion at $3.75/M."""
        assert calculate_cost("google/gemini-3.7-flash", 1_000_000, 0, pricing) == pytest.approx(0.75)
        assert calculate_cost("google/gemini-3.7-flash", 0, 1_000_000, pricing) == pytest.approx(3.75)


class TestUnknownModelIsVisible:
    def test_missing_pricing_logs_a_warning(self, pricing, caplog):
        """A silent None is how this went unnoticed — it must say something."""
        with caplog.at_level(logging.WARNING):
            assert calculate_cost("someone/unpriced-model-9", 100, 10, pricing) is None
        assert any(
            "unpriced-model-9" in r.getMessage() for r in caplog.records
        ), "no warning logged for a model with no pricing entry"
