"""Cron wiring tests: scheduler startup and the recursion guard.

These cover the two failures that make the cronjob tool look broken while
every CRUD path reports success:

1. the tick loop never starting, so jobs are stored but never fire;
2. the recursion guard being process-global, so it both leaks out of a cron
   run and evaporates when a sibling job finishes first.
"""

import asyncio
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.cron import scheduler  # noqa: E402
from sazon_screener.tools import get_tools  # noqa: E402
from sazon_screener.tools.schedule_followup import schedule_followup  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_cron_dir(tmp_path, monkeypatch):
    """Point the job store at a temp dir so tests never touch ~/.sazon/cron."""
    monkeypatch.setenv("SAZON_CRON_DIR", str(tmp_path / "cron"))
    monkeypatch.delenv("SAZON_CRON_RUNNING", raising=False)
    monkeypatch.delenv("SAZON_CRON_HITL_CREATE", raising=False)


class TestSchedulerStartup:
    """The tick loop must actually start when the app boots."""

    def test_scheduler_runs_after_app_startup_when_enabled(self, monkeypatch):
        monkeypatch.setenv("SAZON_CRON_ENABLED", "1")
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        from run_adk import build_app

        app = build_app()
        assert not scheduler.is_running(), "scheduler must not start before boot"
        with TestClient(app):
            assert scheduler.is_running(), (
                "cron tick loop did not start during app startup"
            )
        assert not scheduler.is_running(), "scheduler must stop on shutdown"

    def test_scheduler_stays_off_when_not_enabled(self, monkeypatch):
        monkeypatch.delenv("SAZON_CRON_ENABLED", raising=False)
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        from run_adk import build_app

        with TestClient(build_app()):
            assert not scheduler.is_running()


class TestRecursionGuard:
    """The guard must be scoped to the running job, not the whole process."""

    def test_guard_holds_while_a_sibling_job_finishes_first(self):
        """A long job stays guarded after a short job completes beside it."""
        results: dict[str, dict] = {}

        async def quick(job_id, prompt):
            await asyncio.sleep(0.02)
            return "quick done"

        async def slow(job_id, prompt):
            await asyncio.sleep(0.10)  # still running when `quick` finishes
            results["inner"] = schedule_followup(
                candidate_name="sneaky", hours=1, note="recursive"
            )
            return "slow done"

        async def go():
            await asyncio.gather(
                scheduler.run_one_job(
                    {"id": "quick", "name": "q", "prompt": "p",
                     "schedule": "every 1h", "delivery": "local"}, quick),
                scheduler.run_one_job(
                    {"id": "slow", "name": "s", "prompt": "p",
                     "schedule": "every 1h", "delivery": "local"}, slow),
            )

        asyncio.run(go())
        assert results["inner"]["status"] == "error", (
            "a cron run was able to schedule another job"
        )

    def test_guard_does_not_block_ordinary_turns(self):
        """A user's create must succeed while an unrelated cron job runs."""
        outcome: dict[str, dict] = {}

        async def busy(job_id, prompt):
            await asyncio.sleep(0.10)
            return "done"

        async def go():
            task = asyncio.create_task(
                scheduler.run_one_job(
                    {"id": "busy", "name": "b", "prompt": "p",
                     "schedule": "every 1h", "delivery": "local"}, busy)
            )
            await asyncio.sleep(0.03)  # mid-run: a real user asks for a job
            outcome["user"] = schedule_followup(
                candidate_name="Real Candidate", hours=1, note="ordinary turn"
            )
            await task

        asyncio.run(go())
        assert outcome["user"]["status"] == "ok", (
            "an ordinary turn was blocked by an unrelated cron run"
        )


class TestDevUI:
    """The built-in ADK UI can be served by our own server, which — unlike
    ``adk web`` — also runs the cron scheduler."""

    def test_dev_ui_is_served_when_adk_web_is_enabled(self, monkeypatch):
        monkeypatch.setenv("ADK_WEB", "true")
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        from run_adk import build_app

        with TestClient(build_app()) as client:
            assert client.get("/dev-ui/").status_code == 200

    def test_dev_ui_is_absent_by_default(self, monkeypatch):
        monkeypatch.delenv("ADK_WEB", raising=False)
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        from run_adk import build_app

        with TestClient(build_app()) as client:
            assert client.get("/dev-ui/").status_code == 404


class TestAppNameConsistency:
    """Our runner and ADK must address sessions by the SAME app name.

    ADK keys sessions on (app_name, user_id, session_id) and derives its
    app name from the agent package directory. If our own runner uses a
    different spelling, a scheduled follow-up silently opens a *new* blank
    session instead of resuming the conversation that created it.
    """

    def test_runner_app_name_is_one_adk_serves(self, monkeypatch):
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        from run_adk import build_app

        app = build_app()
        with TestClient(app) as client:
            served = client.get("/list-apps").json()
        assert app.state.app_name in served, (
            f"runner uses {app.state.app_name!r}, but ADK serves {served} — "
            "sessions written by one are invisible to the other"
        )


class TestSingleSchedulingTool:
    """The agent gets exactly ONE way to schedule work.

    Two overlapping cron tools invite the model to pick the wrong one — and
    only `schedule_followup` records the origin and session a follow-up needs.
    Job CRUD is an operator concern, served by the /cron HTTP routes.
    """

    def test_schedule_followup_is_the_only_scheduling_tool(self):
        names = {getattr(t, "name", getattr(t, "__name__", "")) for t in get_tools()}
        assert "schedule_followup" in names
        assert "cronjob" not in names, (
            "the agent still has a second, overlapping scheduling tool"
        )


class TestVoiceAndDevUICoexist:
    """Voice is demoed through the dev UI, so streaming mode must serve both.

    The streaming branch used to build a bare FastAPI app, so /dev-ui/ was
    404 whenever STREAMING_ENABLED=true — voice worked only through the raw
    WebSocket client or a separate `adk web` process.
    """

    def test_streaming_mode_still_serves_the_dev_ui(self, monkeypatch):
        monkeypatch.setenv("STREAMING_ENABLED", "true")
        monkeypatch.setenv("ADK_WEB", "true")
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key-not-used-at-boot")
        from run_adk import build_app

        with TestClient(build_app()) as client:
            assert client.get("/dev-ui/").status_code == 200

    def test_streaming_mode_mounts_the_voice_websocket(self, monkeypatch):
        monkeypatch.setenv("STREAMING_ENABLED", "true")
        monkeypatch.setenv("ADK_WEB", "true")
        monkeypatch.setenv("DEV_MODE", "true")
        monkeypatch.setenv("GOOGLE_API_KEY", "test-key-not-used-at-boot")
        from run_adk import build_app

        app = build_app()
        paths = {getattr(r, "path", "") for r in app.routes}
        assert "/ws/{user_id}/{session_id}" in paths
        assert any(getattr(r, "path", "") == "/static" for r in app.routes)

    def test_text_mode_has_no_voice_websocket(self, monkeypatch):
        monkeypatch.setenv("STREAMING_ENABLED", "false")
        monkeypatch.setenv("DEV_MODE", "true")
        from run_adk import build_app

        paths = {getattr(r, "path", "") for r in build_app().routes}
        assert "/ws/{user_id}/{session_id}" not in paths
