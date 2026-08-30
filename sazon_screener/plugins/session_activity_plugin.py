"""Stamps every screening turn so quiet sessions can be found later.

The cron tick sweeps for candidates who stopped replying
(``cron.scheduler.sweep_inactive_sessions``); it can only do that if
something records when each session was last active. That is this plugin.

It runs on ``after_run_callback`` — the end of a full runner turn — rather
than a tool or model hook, so a turn where the candidate says something the
agent simply answers still counts as activity.
"""

from __future__ import annotations

import logging

from google.adk.plugins.base_plugin import BasePlugin

from ..activity import record_activity
from ..cron.isolation import active_cron_run
from ..invocation import origin_from_session_id

logger = logging.getLogger(__name__)


class SessionActivityPlugin(BasePlugin):
    """Records last-activity per session for inactivity re-engagement."""

    def __init__(self) -> None:
        super().__init__(name="session_activity")

    async def after_run_callback(self, *, invocation_context) -> None:
        # A follow-up runs through this same runner. Stamping the session
        # for it would mean the agent's own nudge counts as the candidate
        # coming back — resetting the attempts budget and queueing another
        # nudge on the next tick, forever.
        if active_cron_run() is not None:
            return

        session = getattr(invocation_context, "session", None)
        session_id = getattr(session, "id", None)
        if not session_id:
            return
        try:
            record_activity(
                str(session_id),
                str(getattr(session, "user_id", "") or ""),
                origin=origin_from_session_id(str(session_id)),
            )
        except Exception:
            # Activity tracking must never take down a screening turn.
            logger.exception("activity: could not record session %s", session_id)
