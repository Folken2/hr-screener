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
from sazon_screener.gateways._common import origin_from_session_id  # noqa: E402
from sazon_screener.tools.schedule_followup import schedule_followup  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_cron_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("SAZON_CRON_DIR", str(tmp_path / "cron"))


class TestOriginFromSessionId:
    def test_telegram_dm_session_yields_the_users_chat_id(self):
        assert origin_from_session_id("telegram:dm:12345") == {
            "platform": "telegram", "chat_id": "12345",
        }

    def test_telegram_group_session_yields_the_group_chat_id(self):
        assert origin_from_session_id("telegram:group:-100777") == {
            "platform": "telegram", "chat_id": "-100777",
        }

    def test_slack_dm_session_yields_the_channel(self):
        assert origin_from_session_id("slack:dm:T1:D99") == {
            "platform": "slack", "channel": "D99",
        }

    def test_unknown_session_shape_yields_nothing(self):
        assert origin_from_session_id("cron:abc:def") is None


class TestScheduleFollowup:
    def _ctx(self, session_id="telegram:dm:12345", user_id="telegram:12345"):
        return SimpleNamespace(session=SimpleNamespace(id=session_id, user_id=user_id))

    def test_records_origin_so_delivery_can_reach_the_candidate(self):
        result = schedule_followup(
            candidate_name="Ana Ruiz", hours=2, note="viaja manana",
            tool_context=self._ctx(),
        )
        assert result["status"] == "ok"
        job = get_service().list_jobs()[0]
        assert job["origin"] == {"platform": "telegram", "chat_id": "12345"}

    def test_records_the_originating_session_so_history_is_available(self):
        schedule_followup(
            candidate_name="Ana Ruiz", hours=2, note="viaja manana",
            tool_context=self._ctx(),
        )
        job = get_service().list_jobs()[0]
        assert job["session"] == {
            "user_id": "telegram:12345", "session_id": "telegram:dm:12345",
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
        job = {"id": "j1", "session": {"user_id": "telegram:1", "session_id": "telegram:dm:1"}}
        assert scheduler.session_for_job(job) == ("telegram:1", "telegram:dm:1")

    def test_falls_back_to_a_fresh_cron_session(self):
        user_id, session_id = scheduler.session_for_job({"id": "j2"})
        assert user_id == "cron"
        assert session_id.startswith("cron:j2:")
