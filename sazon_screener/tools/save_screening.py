"""
Save screening results tool for sazon-screener.

Stores completed candidate screening results as timestamped JSON files
under the agent's data/screenings/ directory.
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from google.adk.tools import FunctionTool, ToolContext

from ..config.paths import _PKG

logger = logging.getLogger(__name__)

CITIES = [
    "madrid", "barcelona", "valencia", "seville", "sevilla",
    "mexico city", "ciudad de méxico", "ciudad de mexico", "cdmx", "df",
    "guadalajara", "monterrey",
]
AVAILABILITY = ["full-time", "part-time", "weekends"]
SCHEDULE = ["morning", "afternoon", "evening", "flexible"]


def _invalid(message: str) -> dict:
    """Return a tool error the model can act on.

    Never raises: a rejected field should send the agent back to re-ask the
    candidate, which only works if the tool answers instead of crashing.
    """
    logger.info("Screening rejected: %s", message)
    return {"success": False, "error": message}


# Values the model sends for a stage the conversation never reached. A
# disqualification at the licence gate leaves stages 3-7 unasked, and the
# model has to put *something* in a required string parameter.
_UNANSWERED = {"", "n/a", "na", "none", "null", "-", "--", "unknown", "desconocido", "sin datos"}


def _unanswered(value) -> bool:
    return value is None or str(value).strip().lower() in _UNANSWERED


def _validate(
    full_name: str,
    city: str,
    availability: str,
    preferred_schedule: str,
    delivery_experience_years,
    disqualified: bool,
) -> Optional[str]:
    """Return an error message if the record is not persistable, else None.

    The model fills these fields from free-form conversation, so the prompt is
    the first line of defence and this is the second — the record on disk is a
    contract with the ATS and the analytics, and it should not be able to hold
    a value the rest of the system cannot interpret.
    """
    if not full_name or not full_name.strip():
        return "full_name is required and cannot be empty."

    # An out-of-area city is the *reason* for the city gate, so it has to be
    # persistable when it comes with a disqualification — otherwise every
    # rejection disappears from the funnel.
    if not disqualified and (city is None or city.strip().lower() not in CITIES):
        return (
            f"city '{city}' is not a Grupo Sazón service area. Valid: Madrid, Barcelona, "
            "Valencia, Seville, Mexico City, Guadalajara, Monterrey. If the candidate is "
            "outside the service area, save with disqualified=True instead."
        )

    # Same reasoning as the city carve-out above: a candidate rejected at the
    # licence gate never answered these. Demanding an enum value for a stage
    # that never happened is what makes the model invent one — the tool's own
    # error message lists the legal values, so it obligingly picks one.
    if not (disqualified and _unanswered(availability)):
        if availability is None or availability.strip().lower() not in AVAILABILITY:
            return f"availability '{availability}' is invalid. Must be one of: {', '.join(AVAILABILITY)}."

    if not (disqualified and _unanswered(preferred_schedule)):
        if preferred_schedule is None or preferred_schedule.strip().lower() not in SCHEDULE:
            return f"preferred_schedule '{preferred_schedule}' is invalid. Must be one of: {', '.join(SCHEDULE)}."

    # None is meaningful — "asked, not answered" per SKILL.md — but a negative
    # year count is not.
    if delivery_experience_years is not None and delivery_experience_years < 0:
        return "delivery_experience_years cannot be negative (use null if unknown)."

    return None


def _screenings_dir() -> Path:
    """Return the data/screenings/ directory under the agent root."""
    return _PKG.parent / "data" / "screenings"


def save_screening_result(
    full_name: str,
    has_drivers_license: bool,
    city: str,
    availability: str,
    preferred_schedule: str,
    delivery_experience_years: Optional[float],
    delivery_platform: Optional[str],
    start_date: str,
    disqualified: bool = False,
    disqualification_reason: Optional[str] = None,
    language: str = "es",
    tool_context: ToolContext = None,
) -> dict:
    """Save a completed screening result to disk as JSON.

    Creates the data/screenings/ directory under the agent's root and
    writes a timestamped JSON file with the full screening record.

    Args:
        full_name: The candidate's full name.
        has_drivers_license: Whether the candidate holds a valid driver's license.
        city: The candidate's city, as they gave it (must be a service area
            unless disqualified). Pass "N/A" if the conversation ended before
            you asked — never guess a city the candidate did not say.
        availability: Availability type — full-time, part-time, or weekends.
            Pass "N/A" if never asked (allowed when disqualified=True).
        preferred_schedule: Preferred shift — morning, afternoon, evening, or
            flexible. Pass "N/A" if never asked (allowed when disqualified=True).
        delivery_experience_years: Years of delivery experience (can be None).
        delivery_platform: Previous delivery platform (Glovo, Uber Eats, etc.) or None.
        start_date: When the candidate can start (date string), or "N/A" if
            the screening ended before you asked.
        disqualified: Whether the candidate was disqualified during screening.
        disqualification_reason: Why the candidate was disqualified, if applicable.
        language: The language the screening was conducted in (es or en).

    Returns:
        On success, a dict with ``success=True``, ``file_path`` and a
        human-readable ``summary``. On a validation failure, ``success=False``
        and an ``error`` naming the allowed values so the agent can re-ask.
    """
    error = _validate(
        full_name, city, availability, preferred_schedule,
        delivery_experience_years, disqualified,
    )
    if error:
        return _invalid(error)

    now = datetime.now(timezone.utc)
    timestamp = now.strftime("%Y%m%d_%H%M%S")
    safe_name = "".join(c if c.isalnum() or c in "_-" else "_" for c in full_name.lower().replace(" ", "_"))

    record = {
        "screened_at": now.isoformat(),
        "full_name": full_name,
        "has_drivers_license": has_drivers_license,
        # Unanswered stages are stored as null, not "N/A": the analytics
        # funnel and any ATS mapping can distinguish "not asked" from a value.
        "city": None if _unanswered(city) else city,
        "availability": None if _unanswered(availability) else availability,
        "preferred_schedule": None if _unanswered(preferred_schedule) else preferred_schedule,
        "delivery_experience_years": delivery_experience_years,
        "delivery_platform": delivery_platform,
        "start_date": start_date,
        "disqualified": disqualified,
        "disqualification_reason": disqualification_reason,
        "language": language,
    }

    out_dir = _screenings_dir()
    out_dir.mkdir(parents=True, exist_ok=True)

    filename = f"{timestamp}_{safe_name}.json"
    file_path = out_dir / filename

    file_path.write_text(
        json.dumps(record, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    status = "DESCALIFICADO" if disqualified else "APTO"
    # Only report stages the conversation actually reached: a candidate
    # rejected at the licence gate has no city or availability to confirm.
    lines = [f"{full_name} — {status}"]
    collected = [
        (label, value)
        for label, value in (
            ("Ciudad", city),
            ("Disponibilidad", availability),
            ("Horario", preferred_schedule),
        )
        if not _unanswered(value)
    ]
    if collected:
        lines.append(" | ".join(f"{label}: {value}" for label, value in collected))
    if delivery_experience_years is not None:
        platform = f" en {delivery_platform}" if delivery_platform else ""
        lines.append(f"Experiencia: {delivery_experience_years:.1f} años{platform}")
    if not _unanswered(start_date):
        lines.append(f"Inicio: {start_date}")
    summary = "\n".join(lines)
    if disqualification_reason:
        summary += f"\nMotivo: {disqualification_reason}"

    logger.info("Screening saved: %s → %s", full_name, filename)

    # A finished screening is not a candidate who went quiet: take it out of
    # scope so the inactivity sweep never nudges someone already recorded.
    session_id = getattr(getattr(tool_context, "session", None), "id", None)
    if session_id:
        try:
            from ..activity import close_session

            close_session(str(session_id), reason="screening_saved")
        except Exception:
            logger.exception("activity: could not close session %s", session_id)

        # close_session only covers the inactivity sweep. A follow-up the
        # agent scheduled earlier ("viajo manana") is a job the tick loop
        # fires on status alone, so it would still ask a recorded candidate
        # to resume the interview. Best-effort: the screening is the product.
        try:
            from ..cron.service import get_service

            cancelled = get_service().cancel_for_session(
                str(session_id), reason="screening_saved"
            )
            if cancelled:
                logger.info(
                    "cron: cancelled %d follow-up(s) for saved screening %s",
                    len(cancelled), session_id,
                )
        except Exception:
            logger.exception(
                "cron: could not cancel follow-ups for session %s", session_id
            )

    return {
        "success": True,
        "file_path": str(file_path),
        "summary": summary,
    }


save_screening_tool = FunctionTool(save_screening_result)