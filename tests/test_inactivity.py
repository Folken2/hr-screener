"""Inactivity-triggered re-engagement.

Until now a candidate was only followed up if they *announced* an absence.
One who simply stops replying was never contacted again. These tests cover
the decision rules; the sweep that acts on them is wired into the cron tick.
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.activity import (  # noqa: E402
    Entry,
    close_session,
    due_for_followup,
    load_entries,
    record_activity,
)

NOW = datetime(2026, 8, 30, 14, 0, tzinfo=timezone.utc)  # 16:00 in Madrid


def _entry(minutes_idle, **overrides):
    data = dict(
        session_id="s1",
        user_id="u1",
        last_activity_at=(NOW - timedelta(minutes=minutes_idle)).isoformat(),
        status="open",
        attempts=0,
        origin=None,
    )
    data.update(overrides)
    return Entry(**data)


class TestDueForFollowup:
    def _due(self, entries, **kw):
        opts = dict(now=NOW, idle_after=timedelta(minutes=30), max_attempts=1,
                    abandon_after=timedelta(hours=48), quiet_hours=(22, 8))
        opts.update(kw)
        return [e.session_id for e in due_for_followup(entries, **opts)]

    def test_a_session_quiet_past_the_threshold_is_due(self):
        assert self._due([_entry(31)]) == ["s1"]

    def test_a_session_still_within_the_threshold_is_not(self):
        assert self._due([_entry(29)]) == []

    def test_a_closed_session_is_never_followed_up(self):
        assert self._due([_entry(120, status="closed")]) == []

    def test_the_attempts_cap_is_respected(self):
        assert self._due([_entry(120, attempts=1)]) == []
        assert self._due([_entry(120, attempts=1)], max_attempts=2) == ["s1"]

    def test_a_long_abandoned_session_is_dropped_not_chased(self):
        """Past the cutoff we stop rather than message someone days later."""
        assert self._due([_entry(60 * 49)]) == []

    def test_quiet_hours_suppress_the_follow_up(self):
        """03:00 local is not the moment to ping a candidate."""
        night = datetime(2026, 8, 31, 1, 0, tzinfo=timezone.utc)  # 03:00 Madrid
        assert self._due([_entry(120)], now=night) == []

    def test_outside_quiet_hours_it_fires_again(self):
        morning = datetime(2026, 8, 31, 7, 0, tzinfo=timezone.utc)  # 09:00 Madrid
        assert self._due([_entry(120)], now=morning) == ["s1"]

    def test_a_malformed_timestamp_is_skipped_not_crashed(self):
        assert self._due([_entry(120, last_activity_at="not-a-date")]) == []


class TestActivityStore:
    def test_records_and_reloads_a_session(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path))
        record_activity("s1", "u1", now=NOW)

        entries = load_entries()
        assert [e.session_id for e in entries] == ["s1"]
        assert entries[0].status == "open"

    def test_a_second_turn_updates_the_timestamp_without_duplicating(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path))
        record_activity("s1", "u1", now=NOW)
        later = NOW + timedelta(minutes=5)
        record_activity("s1", "u1", now=later)

        entries = load_entries()
        assert len(entries) == 1
        assert entries[0].last_activity_at == later.isoformat()

    def test_closing_a_session_takes_it_out_of_scope(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path))
        record_activity("s1", "u1", now=NOW)
        close_session("s1", reason="screening_saved")

        assert load_entries()[0].status == "closed"

    def test_closing_an_unknown_session_is_a_no_op(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path))
        close_session("never-seen", reason="screening_saved")  # must not raise
        assert load_entries() == []


class TestSweepCreatesFollowupJobs:
    """The cron tick sweeps quiet sessions into ordinary cron jobs, so
    delivery, output capture and last_error come for free."""

    @pytest.fixture(autouse=True)
    def _isolated(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path / "sessions"))
        monkeypatch.setenv("SAZON_CRON_DIR", str(tmp_path / "cron"))
        monkeypatch.setenv("SAZON_INACTIVITY_ENABLED", "1")
        monkeypatch.setenv("SAZON_INACTIVITY_MINUTES", "30")

    def test_a_quiet_session_becomes_a_job_that_resumes_it(self):
        from sazon_screener.cron.scheduler import sweep_inactive_sessions
        from sazon_screener.cron.service import get_service

        record_activity("s-quiet", "u1", now=NOW - timedelta(minutes=45))
        created = sweep_inactive_sessions(now=NOW)

        assert created == 1
        job = get_service().list_jobs()[0]
        assert job["session"] == {"user_id": "u1", "session_id": "s-quiet"}
        assert "seguimiento" in job["prompt"].lower() or "retoma" in job["prompt"].lower()

    def test_an_active_session_is_left_alone(self):
        from sazon_screener.cron.scheduler import sweep_inactive_sessions
        from sazon_screener.cron.service import get_service

        record_activity("s-active", "u1", now=NOW - timedelta(minutes=5))

        assert sweep_inactive_sessions(now=NOW) == 0
        assert get_service().list_jobs() == []

    def test_the_same_session_is_not_swept_twice(self):
        """attempts is incremented when the job is created, so the next tick
        finds nothing — otherwise every tick would queue another nudge."""
        from sazon_screener.cron.scheduler import sweep_inactive_sessions

        record_activity("s-quiet", "u1", now=NOW - timedelta(minutes=45))

        assert sweep_inactive_sessions(now=NOW) == 1
        assert sweep_inactive_sessions(now=NOW + timedelta(minutes=1)) == 0

    def test_a_closed_session_is_never_swept(self):
        from sazon_screener.cron.scheduler import sweep_inactive_sessions

        record_activity("s-done", "u1", now=NOW - timedelta(minutes=45))
        close_session("s-done", reason="screening_saved")

        assert sweep_inactive_sessions(now=NOW) == 0

    def test_disabled_by_default(self, monkeypatch):
        from sazon_screener.cron.scheduler import sweep_inactive_sessions

        monkeypatch.delenv("SAZON_INACTIVITY_ENABLED", raising=False)
        record_activity("s-quiet", "u1", now=NOW - timedelta(minutes=45))

        assert sweep_inactive_sessions(now=NOW) == 0

    def test_a_session_abandoned_past_the_cutoff_is_marked_not_chased(self):
        from sazon_screener.cron.scheduler import sweep_inactive_sessions

        record_activity("s-old", "u1", now=NOW - timedelta(hours=72))

        assert sweep_inactive_sessions(now=NOW) == 0
        assert load_entries()[0].status == "abandoned"


class TestWiring:
    def test_the_plugin_stamps_a_session_on_every_turn(self, tmp_path, monkeypatch):
        """Without this the store stays empty and nothing is ever swept."""
        import asyncio
        from types import SimpleNamespace

        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path))
        from sazon_screener.plugins.session_activity_plugin import SessionActivityPlugin

        ctx = SimpleNamespace(session=SimpleNamespace(id="s-turn", user_id="u9"))
        asyncio.run(SessionActivityPlugin().after_run_callback(invocation_context=ctx))

        assert [e.session_id for e in load_entries()] == ["s-turn"]

    def test_the_plugin_is_in_the_chain(self):
        from sazon_screener.plugins import PLUGIN_INSTANCES

        assert any(type(p).__name__ == "SessionActivityPlugin" for p in PLUGIN_INSTANCES)

    def test_saving_a_screening_closes_the_session(self, tmp_path, monkeypatch):
        """A completed screening must stop being chased."""
        from types import SimpleNamespace

        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path / "sessions"))
        monkeypatch.setattr("sazon_screener.tools.save_screening._screenings_dir",
                            lambda: tmp_path / "screenings")
        record_activity("s-saved", "u1", now=NOW)

        from sazon_screener.tools.save_screening import save_screening_result
        save_screening_result(
            full_name="María López", has_drivers_license=True, city="Madrid",
            availability="full-time", preferred_schedule="morning",
            delivery_experience_years=1.0, delivery_platform="Glovo",
            start_date="lunes",
            tool_context=SimpleNamespace(session=SimpleNamespace(id="s-saved"), state={}),
        )

        assert load_entries()[0].status == "closed"


class TestTheFollowUpIsNotCandidateActivity:
    """A follow-up run must not look like the candidate coming back.

    The agent's own nudge goes through the same runner, so after_run_callback
    fires for it too. If that stamps the session, the attempts budget resets
    and the next tick queues another nudge — forever. Caught in a live run:
    one quiet session produced a second job while the first was still warm.
    """

    @pytest.fixture(autouse=True)
    def _isolated(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path / "sessions"))
        monkeypatch.setenv("SAZON_CRON_DIR", str(tmp_path / "cron"))
        monkeypatch.setenv("SAZON_INACTIVITY_ENABLED", "1")
        monkeypatch.setenv("SAZON_INACTIVITY_MINUTES", "30")

    def test_a_cron_run_does_not_reset_the_followup_budget(self):
        import asyncio
        from types import SimpleNamespace

        from sazon_screener.cron.isolation import cron_isolation
        from sazon_screener.cron.scheduler import sweep_inactive_sessions
        from sazon_screener.plugins.session_activity_plugin import SessionActivityPlugin

        record_activity("s1", "u1", now=NOW - timedelta(minutes=45))
        assert sweep_inactive_sessions(now=NOW) == 1          # first nudge

        # the follow-up itself runs, inside the cron isolation scope
        ctx = SimpleNamespace(session=SimpleNamespace(id="s1", user_id="u1"))
        with cron_isolation("job-1", secrets=None):
            asyncio.run(SessionActivityPlugin().after_run_callback(invocation_context=ctx))

        entry = load_entries()[0]
        assert entry.attempts == 1, "the agent's own follow-up reset the budget"
        assert sweep_inactive_sessions(now=NOW + timedelta(minutes=5)) == 0

    def test_a_real_candidate_turn_does_reset_it(self):
        """When they actually come back, they're eligible again later."""
        import asyncio
        from types import SimpleNamespace

        from sazon_screener.cron.scheduler import sweep_inactive_sessions
        from sazon_screener.plugins.session_activity_plugin import SessionActivityPlugin

        record_activity("s1", "u1", now=NOW - timedelta(minutes=45))
        sweep_inactive_sessions(now=NOW)

        ctx = SimpleNamespace(session=SimpleNamespace(id="s1", user_id="u1"))
        asyncio.run(SessionActivityPlugin().after_run_callback(invocation_context=ctx))

        assert load_entries()[0].attempts == 0
