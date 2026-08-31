"""The follow-up path must reach the candidate, in their own conversation.

``schedule_followup`` creates jobs with ``delivery="origin"``. Without origin
metadata the run happens but ``deliver()`` drops it ("no origin metadata
stored on the job"), and without the originating session the agent wakes up
with no history — even though the prompt it writes says to resume "using the
conversation history above".
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.cron import scheduler  # noqa: E402
from sazon_screener.cron.service import get_service  # noqa: E402
from sazon_screener.invocation import origin_from_session_id  # noqa: E402
from sazon_screener.tools.schedule_followup import schedule_followup  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_cron_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SAZON_CRON_DIR", str(tmp_path / "cron"))


class TestOriginFromSessionId:
    def test_slack_dm_session_yields_the_channel(self):
        assert origin_from_session_id("slack:dm:T1:D99") == {
            "platform": "slack", "channel": "D99",
        }

    def test_slack_thread_session_yields_the_channel(self):
        assert origin_from_session_id("slack:thread:T1:C55:1700000000.1") == {
            "platform": "slack", "channel": "C55",
        }

    def test_truncated_slack_dm_session_yields_nothing(self):
        assert origin_from_session_id("slack:dm:T1") is None

    def test_unknown_session_shape_yields_nothing(self):
        assert origin_from_session_id("cron:abc:def") is None


class TestScheduleFollowup:
    def _ctx(self, session_id="slack:dm:T1:D99", user_id="slack:T1:U42"):
        return SimpleNamespace(session=SimpleNamespace(id=session_id, user_id=user_id))

    def test_records_origin_so_delivery_can_reach_the_candidate(self):
        result = schedule_followup(
            candidate_name="Ana Ruiz", hours=2, note="viaja manana",
            tool_context=self._ctx(),
        )
        assert result["status"] == "ok"
        job = get_service().list_jobs()[0]
        assert job["origin"] == {"platform": "slack", "channel": "D99"}

    def test_records_the_originating_session_so_history_is_available(self):
        schedule_followup(
            candidate_name="Ana Ruiz", hours=2, note="viaja manana",
            tool_context=self._ctx(),
        )
        job = get_service().list_jobs()[0]
        assert job["session"] == {
            "user_id": "slack:T1:U42", "session_id": "slack:dm:T1:D99",
        }

    def test_still_schedules_when_there_is_no_tool_context(self):
        """A follow-up without context must not crash — it just can't deliver."""
        result = schedule_followup(candidate_name="Ana Ruiz", hours=2, note="n")
        assert result["status"] == "ok"
        job = get_service().list_jobs()[0]
        assert job["origin"] is None
        assert job.get("session") is None


class TestSessionForJob:
    def test_reuses_the_recorded_session(self):
        job = {"id": "j1", "session": {"user_id": "slack:T1:U42", "session_id": "slack:dm:T1:D99"}}
        assert scheduler.session_for_job(job) == ("slack:T1:U42", "slack:dm:T1:D99")

    def test_falls_back_to_a_fresh_cron_session(self):
        user_id, session_id = scheduler.session_for_job({"id": "j2"})
        assert user_id == "cron"
        assert session_id.startswith("cron:j2:")


class TestSavedScreeningCancelsFollowups:
    """A finished screening must not leave a follow-up armed.

    ``close_session`` already takes the session out of the inactivity sweep,
    but an announced-absence job created by ``schedule_followup`` is a row in
    jobs.json that the tick loop fires on ``status == "active"`` alone
    (scheduler.py). Without this, a candidate who says "viajo manana", comes
    back, and finishes the screening still gets asked to resume the interview
    two days later.
    """

    @pytest.fixture(autouse=True)
    def _isolated_paths(self, tmp_path, monkeypatch):
        monkeypatch.setenv("SAZON_ACTIVITY_DIR", str(tmp_path / "sessions"))
        # _screenings_dir() is hardcoded under the package; never write to the
        # repo's data/screenings/ from a test.
        from sazon_screener.tools import save_screening as mod

        monkeypatch.setattr(mod, "_screenings_dir", lambda: tmp_path / "screenings")

    def _save(self, session_id="slack:dm:T1:D99"):
        from sazon_screener.tools.save_screening import save_screening_result

        return save_screening_result(
            full_name="Ana Ruiz",
            has_drivers_license=True,
            city="Madrid",
            availability="full-time",
            preferred_schedule="afternoon",
            delivery_experience_years=2.0,
            delivery_platform="Glovo",
            start_date="2026-09-01",
            tool_context=SimpleNamespace(
                session=SimpleNamespace(id=session_id, user_id="slack:T1:U42")
            ),
        )

    def test_cancels_the_followup_for_that_session(self):
        schedule_followup(
            candidate_name="Ana Ruiz", hours=48, note="viaja manana",
            tool_context=SimpleNamespace(
                session=SimpleNamespace(id="slack:dm:T1:D99", user_id="slack:T1:U42")
            ),
        )
        assert get_service().list_jobs()[0]["status"] == "active"

        assert self._save()["success"] is True

        job = get_service().list_jobs()[0]
        assert job["status"] == "cancelled"

    def test_leaves_another_candidates_followup_armed(self):
        for sid in ("slack:dm:T1:D99", "slack:dm:T1:D77"):
            schedule_followup(
                candidate_name="C", hours=48, note="",
                tool_context=SimpleNamespace(
                    session=SimpleNamespace(id=sid, user_id="u")
                ),
            )

        self._save(session_id="slack:dm:T1:D99")

        by_session = {
            j["session"]["session_id"]: j["status"] for j in get_service().list_jobs()
        }
        assert by_session["slack:dm:T1:D99"] == "cancelled"
        assert by_session["slack:dm:T1:D77"] == "active"

    def test_saving_with_no_followup_armed_is_fine(self):
        assert self._save()["success"] is True
        assert get_service().list_jobs() == []

    def test_a_cron_failure_does_not_fail_the_screening(self, monkeypatch):
        """The screening record is the product; cancelling is best-effort."""
        from sazon_screener.cron import service as svc

        monkeypatch.setattr(
            svc, "get_service", lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        assert self._save()["success"] is True
