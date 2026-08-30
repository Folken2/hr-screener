"""Background tick scheduler.

Runs every 60s. On each tick:

1. Acquire the cross-process tick lock (skip the tick if held).
2. Load ``jobs.json``, find jobs where ``next_run_at <= now`` and
   ``status == "active"`` and not already in flight.
3. For each due job, spawn a fresh ADK session, run the prompt, capture
   the final response, write it to the output file, deliver per the
   job's ``delivery`` field, and persist updated metadata.

The scheduler is opt-in: ``SAZON_CRON_ENABLED=1`` to start it. The
FastAPI lifespan in ``run_adk.py`` is responsible for calling
:func:`start_scheduler`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable

from . import storage
from .delivery import deliver, is_silent, strip_silent
from .isolation import cron_isolation
from .schedule import compute_next_run, parse_schedule
from .service import SAZON_CRON_RUNNING_ENV, get_service

logger = logging.getLogger(__name__)

ENV_ENABLED = "SAZON_CRON_ENABLED"
ENV_TICK_SECONDS = "SAZON_CRON_TICK_SECONDS"
DEFAULT_TICK_SECONDS = 60.0

# ── Inactivity re-engagement ─────────────────────────────────────────
# schedule_followup covers a candidate who *announces* an absence. This
# covers the one who just stops replying: each tick sweeps sessions that
# have gone quiet and turns them into ordinary cron jobs.
ENV_INACTIVITY = "SAZON_INACTIVITY_ENABLED"
ENV_INACTIVITY_MINUTES = "SAZON_INACTIVITY_MINUTES"
ENV_INACTIVITY_ATTEMPTS = "SAZON_INACTIVITY_MAX_ATTEMPTS"
ENV_INACTIVITY_ABANDON_HOURS = "SAZON_INACTIVITY_ABANDON_HOURS"
ENV_INACTIVITY_QUIET = "SAZON_INACTIVITY_QUIET_HOURS"

DEFAULT_IDLE_MINUTES = 30.0
DEFAULT_MAX_ATTEMPTS = 1
DEFAULT_ABANDON_HOURS = 48.0
DEFAULT_QUIET_HOURS = (22, 8)

_FOLLOWUP_PROMPT = (
    "El candidato lleva un rato sin responder. Retoma la conversación con "
    "naturalidad y sin reproches: un mensaje breve, cálido, que reconozca la "
    "pausa y repita SOLO la última pregunta pendiente. No repitas etapas ya "
    "respondidas y no empieces la entrevista de nuevo. Si no hubo ninguna "
    "pregunta pendiente, ofrece continuar cuando le venga bien."
)


# Type alias: the runner-invoker signature. Returns the agent's final text.
RunnerInvoker = Callable[[str, str], Awaitable[str]]


def is_enabled() -> bool:
    return os.environ.get(ENV_ENABLED, "").lower() in ("1", "true", "yes")


def inactivity_enabled() -> bool:
    return os.environ.get(ENV_INACTIVITY, "").lower() in ("1", "true", "yes")


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _quiet_hours() -> tuple[int, int]:
    raw = os.environ.get(ENV_INACTIVITY_QUIET, "")
    try:
        start, end = (int(p) for p in raw.split("-", 1))
        return start, end
    except (ValueError, AttributeError):
        return DEFAULT_QUIET_HOURS


def sweep_inactive_sessions(*, now: datetime | None = None) -> int:
    """Turn quiet screening sessions into follow-up jobs. Returns how many.

    Opt-in via SAZON_INACTIVITY_ENABLED. Each due session becomes a normal
    cron job carrying the session to resume, so it inherits the job store,
    delivery and output capture rather than growing a second run path.
    """
    if not inactivity_enabled():
        return 0

    from ..activity import (
        due_for_followup,
        expired,
        load_entries,
        mark_abandoned,
        mark_followed_up,
    )

    now = now or _now()
    entries = load_entries()

    # Give up on the truly cold ones before considering follow-ups, so a
    # stale session is marked once instead of re-examined every tick.
    abandon_after = timedelta(hours=_float_env(ENV_INACTIVITY_ABANDON_HOURS, DEFAULT_ABANDON_HOURS))
    for entry in expired(entries, now=now, abandon_after=abandon_after):
        mark_abandoned(entry.session_id)
        logger.info("cron: session %s abandoned after %.0fh quiet",
                    entry.session_id, abandon_after.total_seconds() / 3600)

    due = due_for_followup(
        load_entries(),
        now=now,
        idle_after=timedelta(minutes=_float_env(ENV_INACTIVITY_MINUTES, DEFAULT_IDLE_MINUTES)),
        max_attempts=int(_float_env(ENV_INACTIVITY_ATTEMPTS, DEFAULT_MAX_ATTEMPTS)),
        abandon_after=abandon_after,
        quiet_hours=_quiet_hours(),
    )

    service = get_service()
    created = 0
    for entry in due:
        try:
            service.create_job(
                name=f"inactivity_{entry.session_id[:16]}",
                prompt=_FOLLOWUP_PROMPT,
                schedule="30s",
                # No push channel for a browser session: the follow-up runs
                # inside the candidate's own conversation, so it shows up in
                # the session itself. A gateway-backed session delivers.
                delivery="origin" if entry.origin else "local",
                origin=entry.origin,
                session={"user_id": entry.user_id, "session_id": entry.session_id},
            )
        except Exception:
            logger.exception("cron: could not queue follow-up for %s", entry.session_id)
            continue
        mark_followed_up(entry.session_id)
        created += 1
        logger.info("cron: queued inactivity follow-up for session %s", entry.session_id)
    return created


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


async def run_one_job(
    job: dict[str, Any],
    invoker: RunnerInvoker,
) -> dict[str, Any]:
    """Execute a single job once. Returns the updated job dict.

    The scheduler is responsible for persistence; this function only does
    the run + delivery + metadata mutation in-memory.
    """
    name = job.get("name", "")
    prompt = job.get("prompt", "")
    delivery = job.get("delivery", "local")
    origin = job.get("origin")
    job_id = job.get("id", "")

    # Recursion guard, for out-of-process children (in-process tools read
    # the isolation ContextVar installed below).
    prev = os.environ.get(SAZON_CRON_RUNNING_ENV)
    os.environ[SAZON_CRON_RUNNING_ENV] = "1"
    try:
        # Install the isolation scope (headless flag + scoped secrets) for the
        # duration of the run. The ContextVars propagate through the awaited
        # runner so the headless-policy plugin and any shell tool see them.
        try:
            with cron_isolation(job_id, secrets=job.get("secrets")):
                response = await invoker(job_id, prompt)
        except Exception as exc:
            logger.exception("cron: job %s invocation failed", job_id)
            job["last_error"] = str(exc)
            response = f"[error] {exc}"
        else:
            job["last_error"] = None
    finally:
        if prev is None:
            os.environ.pop(SAZON_CRON_RUNNING_ENV, None)
        else:
            os.environ[SAZON_CRON_RUNNING_ENV] = prev

    # Always write the output file (even on error, for audit).
    try:
        path = storage.write_output(
            job_id, _format_output_file(job, response),
        )
        job["last_run_output_path"] = str(path)
    except OSError:
        logger.exception("cron: failed to write output for %s", job_id)

    # Deliver (silent prefix is honored inside `deliver`).
    delivery_text = strip_silent(response) if is_silent(response) else response
    await deliver(
        name=name, response=delivery_text, delivery=delivery, origin=origin,
    )

    job["last_run_at"] = _now().isoformat()

    # Compute next run.
    try:
        parsed = parse_schedule(job.get("schedule", ""))
        nxt = compute_next_run(
            parsed, now=_now(),
            last_run_at=_parse_iso(job["last_run_at"]),
        )
        if nxt is None and not parsed.is_recurring:
            job["status"] = "completed"
            job["next_run_at"] = job["last_run_at"]
        else:
            job["next_run_at"] = (nxt or _now()).isoformat()
    except Exception:
        logger.exception("cron: failed to recompute schedule for %s", job_id)
        job["status"] = "paused"

    return job


def _format_output_file(job: dict[str, Any], response: str) -> str:
    return (
        f"# Cron run: {job.get('name')}\n\n"
        f"- job_id: `{job.get('id')}`\n"
        f"- ran_at: {_now().isoformat()}\n"
        f"- schedule: `{job.get('schedule')}`\n"
        f"- delivery: `{job.get('delivery')}`\n\n"
        "## Prompt\n\n"
        f"{job.get('prompt', '')}\n\n"
        "## Response\n\n"
        f"{response}\n"
    )


async def tick_once(invoker: RunnerInvoker, *, in_flight: set[str]) -> int:
    """Run one tick. Returns the number of jobs processed.

    Non-blocking on overlap: if the file lock is held, returns 0 immediately.
    """
    try:
        with storage.acquire_tick_lock():
            return await _do_tick(invoker, in_flight=in_flight)
    except storage.TickLockBusy:
        logger.debug("cron: tick lock busy, skipping")
        return 0


async def _do_tick(invoker: RunnerInvoker, *, in_flight: set[str]) -> int:
    now = _now()
    # Quiet sessions become jobs first, so a due follow-up runs on this same
    # tick rather than waiting for the next one.
    try:
        sweep_inactive_sessions(now=now)
    except Exception:
        logger.exception("cron: inactivity sweep failed")
    service = get_service()
    jobs = service.list_jobs()
    due: list[dict[str, Any]] = []
    for j in jobs:
        if j.get("status") != "active":
            continue
        if j.get("id") in in_flight:
            continue
        nxt = _parse_iso(j.get("next_run_at"))
        if nxt is None or nxt <= now:
            due.append(j)

    if not due:
        return 0

    async def _wrap(job: dict[str, Any]) -> None:
        jid = job["id"]
        in_flight.add(jid)
        try:
            updated = await run_one_job(dict(job), invoker)
            with storage.transaction():
                all_jobs = storage.load_jobs()
                for i, existing in enumerate(all_jobs):
                    if existing.get("id") == jid:
                        all_jobs[i] = updated
                        break
                storage.save_jobs(all_jobs)
        finally:
            in_flight.discard(jid)

    await asyncio.gather(*[_wrap(j) for j in due], return_exceptions=True)
    return len(due)


# ── Public lifespan helpers ──────────────────────────────────────────


class _SchedulerHandle:
    """Tracks the background tick task started by :func:`start_scheduler`."""

    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.in_flight: set[str] = set()
        self.stop_event: asyncio.Event | None = None


_HANDLE = _SchedulerHandle()


async def _loop(invoker: RunnerInvoker, tick_seconds: float) -> None:
    assert _HANDLE.stop_event is not None
    logger.info("cron: scheduler started (tick=%.0fs)", tick_seconds)
    while not _HANDLE.stop_event.is_set():
        try:
            await tick_once(invoker, in_flight=_HANDLE.in_flight)
        except Exception:
            logger.exception("cron: tick raised")
        try:
            await asyncio.wait_for(_HANDLE.stop_event.wait(), timeout=tick_seconds)
        except asyncio.TimeoutError:
            pass
    logger.info("cron: scheduler stopped")


def is_running() -> bool:
    """Whether the background tick loop is currently alive."""
    return _HANDLE.task is not None and not _HANDLE.task.done()


def start_scheduler(invoker: RunnerInvoker) -> None:
    """Kick off the background tick loop. No-op if already running or disabled."""
    if not is_enabled():
        logger.info("cron: SAZON_CRON_ENABLED unset — scheduler disabled")
        return
    if _HANDLE.task is not None and not _HANDLE.task.done():
        return
    tick_seconds = float(os.environ.get(ENV_TICK_SECONDS, str(DEFAULT_TICK_SECONDS)))
    _HANDLE.stop_event = asyncio.Event()
    _HANDLE.task = asyncio.create_task(_loop(invoker, tick_seconds))


async def stop_scheduler() -> None:
    if _HANDLE.task is None:
        return
    if _HANDLE.stop_event is not None:
        _HANDLE.stop_event.set()
    try:
        await asyncio.wait_for(_HANDLE.task, timeout=5.0)
    except asyncio.TimeoutError:
        _HANDLE.task.cancel()
    _HANDLE.task = None
    _HANDLE.stop_event = None


def session_for_job(
    job: dict[str, Any], *, default_user_id: str = "cron"
) -> tuple[str, str]:
    """The (user_id, session_id) a job should run in.

    Jobs scheduled from a conversation carry that session, so the run resumes
    with its history. Everything else gets a fresh, per-run cron session.
    """
    recorded = job.get("session") or {}
    user_id = recorded.get("user_id")
    session_id = recorded.get("session_id")
    if user_id and session_id:
        return str(user_id), str(session_id)
    job_id = job.get("id", "job")
    return default_user_id, f"cron:{job_id}:{uuid.uuid4().hex[:8]}"


def make_default_invoker(
    *, runner: Any, app_name: str, user_id: str = "cron"
) -> RunnerInvoker:
    """Build an invoker that runs a job's prompt through the agent.

    Resumes the conversation the job was scheduled from when it recorded
    one; otherwise runs in a fresh per-job session.
    """
    async def _invoker(job_id: str, prompt: str) -> str:
        from sazon_screener.invocation import ensure_session, invoke_agent

        job = get_service().get_job(job_id) or {"id": job_id}
        run_user_id, session_id = session_for_job(job, default_user_id=user_id)
        await ensure_session(
            runner.session_service, app_name, run_user_id, session_id,
        )
        reply = await invoke_agent(runner, run_user_id, session_id, prompt)
        return reply.text

    return _invoker
