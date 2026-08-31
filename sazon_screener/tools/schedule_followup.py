"""Schedule a follow-up for a candidate who goes quiet mid-conversation.

The agent's only scheduling tool. It records where to deliver the follow-up
(``origin``) and which conversation to resume (``session``), which is what
makes re-engagement land in the candidate's chat with their history intact.
Job CRUD — list/pause/resume/remove — is an operator concern served by the
``/cron`` HTTP routes, deliberately not exposed to the model: the agent's
counterparty is an untrusted candidate, so a tool taking a name or job id
would let one candidate's text mutate another's jobs.

Cancellation is handled deterministically instead — ``save_screening`` calls
``CronService.cancel_for_session``, so a finished screening disarms its own
follow-up without the model deciding anything.
"""

import logging
from datetime import datetime, timezone

from google.adk.tools import FunctionTool

from ..cron.isolation import active_cron_run
from ..cron.service import get_service
from ..invocation import origin_from_session_id

logger = logging.getLogger(__name__)


def schedule_followup(
    candidate_name: str,
    hours: int = 48,
    note: str = "",
    tool_context=None,
) -> dict:
    """Schedule a reminder to follow up with a candidate who paused mid-screening.

    Call this when a candidate says they'll be away ("viajo manana", "te
    escribo luego", etc.) or goes silent. The system will re-engage them
    after the given number of hours.

    Args:
        candidate_name: The candidate's full name (for the job name).
        hours: Hours from now to follow up (default 48).
        note: Short context note about why the follow-up is scheduled
              (e.g. "candidate going on trip, resume at availability stage").

    Returns:
        Dict with the created job info or an error message.
    """
    # A follow-up run is itself unattended: letting it schedule another one
    # turns a paused candidate into an endless re-engagement loop.
    if active_cron_run() is not None:
        return {
            "status": "error",
            "message": (
                "This is already a scheduled follow-up run — it cannot schedule "
                "another. Just reply with the message for the candidate."
            ),
        }

    try:
        svc = get_service()
    except Exception as exc:
        logger.warning("Cron service not available: %s", exc)
        return {
            "status": "error",
            "message": "Scheduler not available in this environment. The follow-up was noted but won't fire automatically.",
            "note": note,
        }

    # Record where this was scheduled from: `origin` is how the unattended
    # run gets delivered back to the candidate, and `session` is how it
    # resumes their conversation with history (the prompt below relies on it).
    session = getattr(tool_context, "session", None)
    session_id = getattr(session, "id", None)
    session_user_id = getattr(session, "user_id", None)
    origin = origin_from_session_id(str(session_id)) if session_id else None
    session_meta = (
        {"user_id": str(session_user_id), "session_id": str(session_id)}
        if session_id and session_user_id
        else None
    )

    safe_name = candidate_name.replace(" ", "_")[:30]
    today = datetime.now(timezone.utc).strftime("%Y%m%d")
    job_name = f"followup_{safe_name}_{today}"
    prompt = (
        f"Follow-up with candidate {candidate_name}. "
        f"Context: {note}. "
        # The follow-up runs in the candidate's own session, so ADK restores
        # the conversation history for it. Do not ask the agent to read the
        # stage tracker from disk — it has no filesystem tool.
        f"Acknowledge the pause naturally and resume the screening from the last "
        f"question you asked, using the conversation history above. "
        f"Do NOT repeat stages the candidate has already answered."
    )

    try:
        job = svc.create_job(
            name=job_name,
            prompt=prompt,
            schedule=f"{hours}h",
            delivery="origin",
            origin=origin,
            session=session_meta,
        )
        logger.info("Follow-up scheduled: %s in %dh -- %s", candidate_name, hours, note)
        return {
            "status": "ok",
            "job_name": job_name,
            "scheduled_in_hours": hours,
            "note": note,
            "candidate": candidate_name,
        }
    except Exception as exc:
        logger.error("Failed to schedule follow-up: %s", exc)
        return {
            "status": "error",
            "message": f"Failed to schedule: {exc}",
        }


schedule_followup_tool = FunctionTool(schedule_followup)