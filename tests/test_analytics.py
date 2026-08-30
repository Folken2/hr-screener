"""Unit tests for screening analytics computations.

Pure functions over fixture data — no LLM calls, no network, no cost.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.analytics.report import format_html  # noqa: E402
from sazon_screener.analytics.data_loader import (  # noqa: E402
    compute_duration_stats,
    compute_trace_stats,
    load_conversations,
)


def _write_conversation(dir_: Path, name: str, **summary) -> None:
    """Write a minimal conversation trace matching ConversationTraceWriter's shape."""
    (dir_ / name).write_text(
        json.dumps({"meta": {"session_id": name}, "turns": [], "summary": summary}),
        encoding="utf-8",
    )


class TestComputeDurationStats:
    def test_averages_total_duration_ms_across_conversations(self):
        convos = [
            {"summary": {"total_duration_ms": 60_000, "turn_count": 8}},
            {"summary": {"total_duration_ms": 120_000, "turn_count": 12}},
        ]

        stats = compute_duration_stats(convos)

        assert stats["conversations"] == 2
        assert stats["avg_duration_s"] == 90.0

    def test_reports_median_duration(self):
        convos = [
            {"summary": {"total_duration_ms": 10_000}},
            {"summary": {"total_duration_ms": 20_000}},
            {"summary": {"total_duration_ms": 90_000}},
        ]

        assert compute_duration_stats(convos)["median_duration_s"] == 20.0

    def test_averages_turn_count(self):
        convos = [
            {"summary": {"total_duration_ms": 1_000, "turn_count": 4}},
            {"summary": {"total_duration_ms": 1_000, "turn_count": 9}},
        ]

        assert compute_duration_stats(convos)["avg_turns"] == 6.5

    def test_ignores_conversations_with_no_duration_rather_than_counting_them_as_zero(self):
        convos = [
            {"summary": {"total_duration_ms": 60_000}},
            {"summary": {}},  # interrupted run — writer never recorded a duration
        ]

        stats = compute_duration_stats(convos)

        assert stats["timed_conversations"] == 1
        assert stats["avg_duration_s"] == 60.0

    def test_empty_input_returns_zeros_without_raising(self):
        stats = compute_duration_stats([])

        assert stats["conversations"] == 0
        assert stats["avg_duration_s"] == 0.0


class TestLoadConversations:
    def test_reads_every_json_file_in_the_conversations_dir(self, tmp_path):
        _write_conversation(tmp_path, "2026-08-30_abc.json", total_duration_ms=5_000)
        _write_conversation(tmp_path, "2026-08-30_def.json", total_duration_ms=7_000)

        assert len(load_conversations(str(tmp_path))) == 2

    def test_missing_dir_returns_empty_list(self, tmp_path):
        assert load_conversations(str(tmp_path / "nope")) == []

    def test_skips_malformed_files_instead_of_failing_the_report(self, tmp_path):
        _write_conversation(tmp_path, "good.json", total_duration_ms=5_000)
        (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")

        assert len(load_conversations(str(tmp_path))) == 1


class TestHtmlReport:
    def test_css_is_not_double_brace_escaped(self):
        """The template is rendered with .replace(), not .format() — doubled
        braces would ship literally and break every CSS rule."""
        html = format_html({"generated_at": "now"})

        style = html[html.index("<style>"): html.index("</style>")]
        assert "{{" not in style

    def test_renders_duration_section_when_conversations_are_timed(self):
        html = format_html({
            "generated_at": "now",
            "duration_stats": {
                "conversations": 2, "timed_conversations": 2,
                "avg_duration_s": 95.0, "median_duration_s": 95.0, "avg_turns": 9.0,
            },
        })

        assert "Conversation Duration" in html
        assert "1m 35s" in html

    def test_omits_duration_section_when_nothing_is_timed(self):
        html = format_html({"generated_at": "now", "duration_stats": {"timed_conversations": 0}})

        assert "Conversation Duration" not in html


class TestAnalyticsRoutes:
    """The dashboard is mounted on the agent's own FastAPI app — one server,
    not a second process on another port."""

    @staticmethod
    def _client():
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from sazon_screener.analytics.routes import router

        app = FastAPI()
        app.include_router(router)
        return TestClient(app)

    def test_analytics_serves_the_html_dashboard(self):
        r = self._client().get("/analytics")

        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
        assert "Sazón Screener" in r.text

    def test_analytics_json_serves_raw_metrics(self):
        r = self._client().get("/analytics.json")

        assert r.status_code == 200
        body = r.json()
        assert "duration_stats" in body
        assert "qual_stats" in body

    def test_json_payload_excludes_raw_event_dumps(self):
        """Metrics only — the raw trace/turn arrays are large and belong to
        the trace viewer, not the dashboard endpoint."""
        body = self._client().get("/analytics.json").json()

        assert "traces" not in body
        assert "conversations" not in body


class TestComputeTraceStats:
    """TracePlugin nests token counts under `usage` and writes a per-call
    `cost_usd`. Reading top-level keys silently yields zero, which shows up
    on the dashboard as a real-looking $0.00."""

    def _llm_response(self, prompt_tokens, completion_tokens, cost_usd=None):
        event = {
            "event": "llm_response",
            "session_id": "s1",
            "model_version": "google/gemini-3.7-flash",
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }
        if cost_usd is not None:
            event["cost_usd"] = cost_usd
        return event

    def test_counts_tokens_nested_under_usage(self):
        stats = compute_trace_stats([self._llm_response(2520, 70)])
        assert stats["total_tokens"] == 2590

    def test_sums_the_cost_the_tracer_already_computed(self):
        """Don't re-derive what TracePlugin priced from pricing.json."""
        stats = compute_trace_stats([
            self._llm_response(2520, 70, cost_usd=0.0021525),
            self._llm_response(4379, 47, cost_usd=0.0034605),
        ])
        assert stats["estimated_cost"] == pytest.approx(0.005613, abs=1e-6)

    def test_falls_back_to_pricing_when_a_trace_predates_cost_tracking(self):
        """Older traces carry usage but no cost_usd."""
        stats = compute_trace_stats([self._llm_response(1_000_000, 0)])
        assert stats["estimated_cost"] == pytest.approx(0.75, abs=1e-3)

    def test_empty_traces_stay_zero(self):
        assert compute_trace_stats([])["estimated_cost"] == 0.0
