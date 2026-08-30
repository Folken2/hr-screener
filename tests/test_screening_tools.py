"""Unit tests for the screening tools, prompt, and guards.

Pure functions and fakes — no LLM calls, no network, no cost.
"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.guardrails.sentiment_guard import (  # noqa: E402
    latest_user_text,
    sentiment_callback,
)
from sazon_screener.prompt.instructions import (  # noqa: E402
    PERSONA_NAME,
    current_time_block,
    get_agent_instruction,
)
from sazon_screener.tools.mark_stage import mark_screening_stage  # noqa: E402
from sazon_screener.tools.save_screening import (  # noqa: E402
    CITIES,
    save_screening_result,
)


def _ctx(session_id="sess-abc123"):
    """Minimal stand-in for ADK's ToolContext."""
    return SimpleNamespace(session=SimpleNamespace(id=session_id), state={})


def _valid(**overrides):
    record = dict(
        full_name="María López García",
        has_drivers_license=True,
        city="Madrid",
        availability="full-time",
        preferred_schedule="morning",
        delivery_experience_years=1.5,
        delivery_platform="Glovo",
        start_date="1 de septiembre",
    )
    record.update(overrides)
    return record


# ── mark_screening_stage ──────────────────────────────────────────────


class TestMarkScreeningStage:
    def test_uses_the_real_session_id_from_tool_context(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.mark_stage._tracker_dir", lambda: tmp_path)

        result = mark_screening_stage("license", tool_context=_ctx("sess-abc123"))

        assert result["status"] == "ok"
        written = json.loads((tmp_path / "sess-abc123.jsonl").read_text().strip())
        assert written["session_id"] == "sess-abc123"

    def test_two_sessions_do_not_share_a_stage_file(self, tmp_path, monkeypatch):
        """Sharing one file is what makes the funnel collapse and re-engagement
        resume the wrong candidate."""
        monkeypatch.setattr("sazon_screener.tools.mark_stage._tracker_dir", lambda: tmp_path)

        mark_screening_stage("license", tool_context=_ctx("sess-one"))
        mark_screening_stage("city", tool_context=_ctx("sess-two"))

        assert (tmp_path / "sess-one.jsonl").exists()
        assert (tmp_path / "sess-two.jsonl").exists()

    def test_rejects_an_unknown_stage_name(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.mark_stage._tracker_dir", lambda: tmp_path)

        assert mark_screening_stage("banana", tool_context=_ctx())["status"] == "error"

    def test_missing_context_does_not_raise(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.mark_stage._tracker_dir", lambda: tmp_path)

        assert mark_screening_stage("greeting", tool_context=None)["status"] == "ok"


# ── save_screening_result validation ──────────────────────────────────


class TestSaveScreeningValidation:
    def test_saves_a_valid_record(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**_valid())

        assert result["success"] is True
        assert len(list(tmp_path.glob("*.json"))) == 1

    def test_rejects_a_city_outside_the_service_areas(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**_valid(city="Zaragoza"))

        assert result["success"] is False
        assert "Zaragoza" in result["error"]
        assert list(tmp_path.glob("*.json")) == []

    def test_still_saves_an_out_of_area_city_when_that_is_the_disqualification(self, tmp_path, monkeypatch):
        """The city gate disqualifies *because* the city is out of area — the
        record must persist or the funnel loses every rejection."""
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(
            **_valid(city="Zaragoza"),
            disqualified=True,
            disqualification_reason="Outside service area (Zaragoza)",
        )

        assert result["success"] is True

    def test_rejects_an_invalid_availability(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        assert save_screening_result(**_valid(availability="banana"))["success"] is False

    def test_rejects_an_invalid_schedule(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        assert save_screening_result(**_valid(preferred_schedule="whenever"))["success"] is False

    def test_rejects_an_empty_name(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        assert save_screening_result(**_valid(full_name="   "))["success"] is False

    def test_accepts_city_aliases_case_insensitively(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        for city in ("madrid", "CDMX", "Ciudad de México", "Sevilla"):
            assert save_screening_result(**_valid(city=city))["success"] is True, city

    def test_rejects_negative_experience_years(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        assert save_screening_result(**_valid(delivery_experience_years=-3))["success"] is False

    def test_null_experience_is_allowed(self, tmp_path, monkeypatch):
        """SKILL.md tells the agent to save null when the candidate names a
        platform but no year count — that is not the same as zero."""
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        assert save_screening_result(**_valid(delivery_experience_years=None))["success"] is True

    def test_error_result_names_the_allowed_values_so_the_agent_can_re_ask(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**_valid(availability="banana"))

        assert "full-time" in result["error"]


# ── sentiment guard ───────────────────────────────────────────────────


def _event(author, text):
    return SimpleNamespace(author=author, content=SimpleNamespace(parts=[SimpleNamespace(text=text)]))


class TestEarlyDisqualificationDoesNotForceFabrication:
    """A candidate disqualified at the licence gate never reaches stages 3-7.

    The tool used to reject the honest "unanswered" record because
    availability/preferred_schedule were not in the enum — and the error
    listed the legal values, so the model re-sent the call with invented
    ones. Eval 02 shows exactly that: a second save carrying city=Madrid,
    availability=full-time for a candidate who said only "Laura Sánchez"
    and that they have no licence.
    """

    def _unanswered(self, **overrides):
        return _valid(
            full_name="Laura Sánchez",
            has_drivers_license=False,
            city="N/A",
            availability="N/A",
            preferred_schedule="N/A",
            delivery_experience_years=None,
            delivery_platform=None,
            start_date="N/A",
            disqualified=True,
            disqualification_reason="No cuenta con carnet de conducir vigente",
            **overrides,
        )

    def test_saves_when_later_stages_were_never_asked(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**self._unanswered())

        assert result["success"] is True, result

    def test_unanswered_fields_persist_as_null_not_a_sentinel(self, tmp_path, monkeypatch):
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        save_screening_result(**self._unanswered())

        record = json.loads(next(tmp_path.glob("*.json")).read_text())
        assert record["availability"] is None
        assert record["preferred_schedule"] is None
        assert record["city"] is None

    def test_summary_omits_stages_that_were_never_asked(self, tmp_path, monkeypatch):
        """The agent reads this summary back to the candidate — "Ciudad: N/A"
        for someone rejected on licence is noise, not information."""
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**self._unanswered())

        assert "N/A" not in result["summary"]
        assert "Laura Sánchez" in result["summary"]
        assert "DESCALIFICADO" in result["summary"]
        assert "No cuenta con carnet" in result["summary"]

    def test_a_qualified_record_still_rejects_a_bogus_availability(self, tmp_path, monkeypatch):
        """The carve-out must not become a hole for records that count."""
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir", lambda: tmp_path)

        result = save_screening_result(**_valid(availability="N/A"))

        assert result["success"] is False
        assert "availability" in result["error"]


class TestLatestUserText:
    def test_reads_the_most_recent_user_event(self):
        session = SimpleNamespace(events=[
            _event("user", "hola"),
            _event("sazon_screener", "¿tu nombre?"),
            _event("user", "no entiendo nada"),
        ])

        assert latest_user_text(session) == "no entiendo nada"

    def test_ignores_agent_events(self):
        session = SimpleNamespace(events=[_event("sazon_screener", "¿tu nombre?")])

        assert latest_user_text(session) == ""

    def test_missing_session_returns_empty(self):
        assert latest_user_text(None) == ""

    def test_event_with_no_content_is_skipped(self):
        session = SimpleNamespace(events=[
            SimpleNamespace(author="user", content=None),
            _event("user", "vale"),
        ])

        assert latest_user_text(session) == "vale"


class TestSentimentCallback:
    def test_stores_detected_sentiment_in_state(self):
        ctx = SimpleNamespace(
            session=SimpleNamespace(events=[_event("user", "no entiendo, ¿puedes explicar?")]),
            state={},
        )

        sentiment_callback(ctx, None)

        assert ctx.state["sentiment"]["level"] == "confused"

    def test_never_blocks_the_model_call(self):
        ctx = SimpleNamespace(session=SimpleNamespace(events=[_event("user", "eres un inútil")]), state={})

        assert sentiment_callback(ctx, None) is None

    def test_survives_a_context_without_a_session(self):
        assert sentiment_callback(SimpleNamespace(state={}), None) is None


# ── time awareness in the prompt ──────────────────────────────────────


class TestInstructionTimeAwareness:
    def test_includes_todays_date(self):
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        assert today in get_agent_instruction()

    def test_names_the_weekday_in_spanish(self):
        weekdays = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

        assert any(d in get_agent_instruction().lower() for d in weekdays)

    def test_covers_both_candidate_timezones(self):
        """Both regions must be represented — by region, not by city name.
        See TestTimeBlockDoesNotLeakCityNames for why the city names went."""
        text = get_agent_instruction()

        assert "España" in text and "México" in text

    def test_still_contains_the_static_identity_prompt(self):
        assert PERSONA_NAME in get_agent_instruction()

    def test_the_persona_is_introduced_with_feminine_agreement(self):
        """Spanish articles have to track the persona's gender — 'el asistente'
        alongside a female name reads as a bug to every candidate."""
        text = get_agent_instruction()

        assert f"Eres {PERSONA_NAME}, la asistente virtual" in text
        assert "el asistente virtual" not in text


class TestTimeBlockDoesNotLeakCityNames:
    """The per-turn date block names two timezones. If it spells them with
    city names, those cities sit in context on every single turn — and they
    are valid `city` values. Eval 02 saved `city="Madrid"` for a candidate
    who was disqualified before the city question was ever asked; Madrid was
    the most available city token in the prompt.
    """

    def test_no_service_area_city_appears_in_the_date_block(self):
        block = current_time_block().lower()
        leaked = [c for c in CITIES if c in block]
        assert not leaked, (
            f"the date block names service-area cities {leaked} — the model can "
            "fill an unasked city field from it"
        )

    def test_the_block_still_gives_both_regions_and_a_utc_reference(self):
        block = current_time_block()
        assert "España" in block and "México" in block
        assert "UTC" in block
