"""Which screenings are still open, and when the candidate last spoke.

A candidate who *announces* an absence gets a follow-up from
``schedule_followup``. One who simply stops replying used to get nothing —
nothing in the system watched for silence. This module is that watch: every
turn stamps the session here, and the cron tick sweeps for sessions that have
gone quiet (see ``cron.scheduler.sweep_inactive_sessions``).

The store is a single JSON file of open screenings, deliberately the same
shape as ``data/stage_tracker/``: small, inspectable, and easy to swap for a
table when screenings outgrow files.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# Quiet hours are evaluated in one reference timezone rather than per
# candidate: the record does not carry a city until the city stage completes,
# and a follow-up is most useful *before* then. Spain is the larger market.
QUIET_HOURS_TZ = "Europe/Madrid"


@dataclass
class Entry:
    """One open screening conversation."""

    session_id: str
    user_id: str
    last_activity_at: str
    status: str = "open"          # open | closed | abandoned
    attempts: int = 0
    origin: Optional[dict[str, Any]] = None

    def idle_for(self, now: datetime) -> Optional[timedelta]:
        """How long since the candidate last spoke, or None if unparseable."""
        try:
            last = datetime.fromisoformat(self.last_activity_at)
        except (TypeError, ValueError):
            return None
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        return now - last


# ── store ────────────────────────────────────────────────────────────


def _activity_dir() -> Path:
    return Path(os.path.expanduser(os.getenv("SAZON_ACTIVITY_DIR", "./data/sessions")))


def _store() -> Path:
    return _activity_dir() / "activity.json"


def load_entries() -> list[Entry]:
    path = _store()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.exception("activity: store unreadable — starting empty")
        return []
    entries = []
    for item in raw if isinstance(raw, list) else []:
        try:
            entries.append(Entry(**item))
        except TypeError:
            continue  # a shape we don't recognise is not worth crashing over
    return entries


def save_entries(entries: Iterable[Entry]) -> None:
    d = _activity_dir()
    d.mkdir(parents=True, exist_ok=True)
    tmp = _store().with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps([asdict(e) for e in entries], indent=2), encoding="utf-8")
    os.replace(tmp, _store())


def record_activity(
    session_id: str,
    user_id: str,
    *,
    origin: Optional[dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> None:
    """Stamp a session as active. Called once per turn; upserts."""
    if not session_id:
        return
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    entries = load_entries()
    for e in entries:
        if e.session_id == session_id:
            e.last_activity_at = stamp
            e.user_id = user_id or e.user_id
            if origin:
                e.origin = origin
            if e.status == "open":
                # A candidate who came back resets the follow-up budget.
                e.attempts = 0
            break
    else:
        entries.append(Entry(session_id=session_id, user_id=user_id,
                             last_activity_at=stamp, origin=origin))
    save_entries(entries)


def close_session(session_id: str, *, reason: str = "") -> None:
    """Take a session out of scope — screening saved, or conversation ended."""
    entries = load_entries()
    for e in entries:
        if e.session_id == session_id:
            e.status = "closed"
            save_entries(entries)
            logger.info("activity: session %s closed (%s)", session_id, reason)
            return


def mark_followed_up(session_id: str) -> None:
    entries = load_entries()
    for e in entries:
        if e.session_id == session_id:
            e.attempts += 1
            save_entries(entries)
            return


def mark_abandoned(session_id: str) -> None:
    entries = load_entries()
    for e in entries:
        if e.session_id == session_id:
            e.status = "abandoned"
            save_entries(entries)
            return


# ── the decision ─────────────────────────────────────────────────────


def in_quiet_hours(now: datetime, quiet_hours: tuple[int, int]) -> bool:
    """True inside the do-not-disturb window, in the reference timezone."""
    start, end = quiet_hours
    if start == end:
        return False
    local_hour = now.astimezone(ZoneInfo(QUIET_HOURS_TZ)).hour
    if start < end:                      # e.g. 1..6
        return start <= local_hour < end
    return local_hour >= start or local_hour < end   # e.g. 22..8, wrapping


def due_for_followup(
    entries: Iterable[Entry],
    *,
    now: datetime,
    idle_after: timedelta,
    max_attempts: int,
    abandon_after: timedelta,
    quiet_hours: tuple[int, int],
) -> list[Entry]:
    """Sessions that have gone quiet long enough to deserve a nudge.

    Pure: every input is passed in, including the clock, so the rules are
    testable without sleeping or patching time.
    """
    if in_quiet_hours(now, quiet_hours):
        return []

    due: list[Entry] = []
    for e in entries:
        if e.status != "open":
            continue
        idle = e.idle_for(now)
        if idle is None:
            logger.warning("activity: session %s has an unreadable timestamp", e.session_id)
            continue
        if idle >= abandon_after:
            continue          # too late to be welcome; the sweep marks these
        if idle < idle_after:
            continue
        if e.attempts >= max_attempts:
            continue
        due.append(e)
    return due


def expired(entries: Iterable[Entry], *, now: datetime, abandon_after: timedelta) -> list[Entry]:
    """Open sessions past the cutoff — chased long enough, give up."""
    out = []
    for e in entries:
        if e.status != "open":
            continue
        idle = e.idle_for(now)
        if idle is not None and idle >= abandon_after:
            out.append(e)
    return out
