"""Sentiment guard — detects frustrated/confused candidates and flags escalation.

Runs on ADK's ``before_model_callback`` so it sees *every* candidate message,
not only the turns that happen to call a tool. Uses heuristic pattern matching
(no ML, no API calls) and writes the result to session state under
``sentiment``, which the system prompt reads back to adjust tone.
"""

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ── Signal patterns ───────────────────────────────────────────────────

# Explicit complaints — one is enough to call a candidate annoyed.
_ANNOYED_STRONG = [
    r"\bya\s+te\s+he\s+dich[ao]\b",
    r"\bno\s+me\s+hagas\s+perder\s+(el\s+)?tiempo\b",
    r"\bestoy\s+(hart[ao]|cansad[ao])\b",
    r"\bme\s+tien[es]\s+hart[ao]\b",
    r"\bdej[ae]\s+de\s+preguntar\b",
    r"\b(esto\s+)?es\s+una\s+p[eé]rdida\s+de\s+tiempo\b",
    r"\bno\s+(quiero|voy\s+a)\s+responder\b",
]

# Ambiguous phrasing — "¿me lo repites otra vez?" is as often a polite request
# as a complaint, so these need corroboration before they mean anything.
_ANNOYED_WEAK = [
    r"\botra\s+vez\b",
    r"\b(ya\s+)?dije\b",
]

_CONFUSION_PATTERNS = [
    r"\bno\s+entien[dt]o\b",
    r"\bno\s+s[eé]\b",
    r"\bqu[eé]\s+(significa|es|quieres decir)\b",
    r"\bno\s+te\s+entiendo\b",
    r"\brep[ií]tem[ea]\b",
    r"\bpuedes\s+explicar\b",
    r"\bconfus[oó]\b",
    r"\bno\s+est[aá]\s+claro\b",
    r"\ba\s+q[uú]\s+te\s+refieres\b",
    r"\bno\s+comprendo\b",
    r"\bno\s+te\s+entiendo\b",
    r"\bm[eá]s\s+explico\b",
]

_ESCALATE_PATTERNS = [
    r"\btont[oai]\b",
    r"\bin[uú]til\b",
    r"\bidiot[ao]\b",
    r"\best[úu]pid[oao]\b",
    r"\bimb[eé]cil\b",
    r"\bhijo\s+de\s+puta\b",
    r"\bvi[oó]late\b",
    r"\bdenuncio\b",
    r"\babogad[oai]\b",
    r"\bdemanda\b",
    r"\bqueja\s+formal\b",
]

# Signal weights. Explicit lexical matches are strong evidence; caps and
# punctuation are weak corroboration. A single explicit complaint reaches the
# annoyed threshold on its own; no amount of styling does.
_W_ESCALATE = 0.7
_W_ANNOYED_STRONG = 0.35
_W_ANNOYED_WEAK = 0.15
_W_CONFUSED = 0.30
_W_STYLE_CAPS = 0.12
_W_STYLE_PUNCT = 0.10
_W_STYLE_NEGATIVE = 0.12

_T_ANNOYED = 0.35
_T_CONFUSED = 0.30

_NEGATIVE_WORDS = {
    "no", "nunca", "jamás", "nadie", "nada", "mal", "peor",
    "horrible", "terrible", "pésimo", "decepcionante",
}


def _count_caps(text: str) -> float:
    """Ratio of uppercase letters in alphabetic chars. Returns 0.0 for empty."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if c.isupper()) / len(letters)


def _count_punctuation_excess(text: str) -> int:
    """Count repeated ! and ? sequences (e.g. '!!!' counts as 1, '?!?' as 2)."""
    count = 0
    for m in re.finditer(r"[!?]{2,}", text):
        count += 1
    for m in re.finditer(r"[!?][?!]", text):
        count += 1
    return count


def detect_sentiment(user_message: str) -> dict[str, Any]:
    """Detect sentiment level in a user message.

    Returns:
        dict with keys:
          level: "neutral" | "annoyed" | "confused" | "escalate"
          signals: list of matching signal names
          score: 0.0 to 1.0 confidence
    """
    if not user_message or not user_message.strip():
        return {"level": "neutral", "signals": [], "score": 0.0}

    text = user_message.strip()
    signals: list[str] = []
    lower = text.lower()

    # Each category is scored on its own. Blending them into a single number
    # made stacked confusion phrases read as annoyance, and made explicit
    # complaints indistinguishable from stray punctuation.
    escalate_score = 0.0
    annoyed_score = 0.0
    confused_score = 0.0

    for pat in _ESCALATE_PATTERNS:
        if re.search(pat, lower):
            signals.append("escalate: insult or threat detected")
            escalate_score += _W_ESCALATE

    for pat in _ANNOYED_STRONG:
        if re.search(pat, lower):
            signals.append(f"annoyed (explicit): {pat}")
            annoyed_score += _W_ANNOYED_STRONG

    for pat in _ANNOYED_WEAK:
        if re.search(pat, lower):
            signals.append(f"annoyed (ambiguous): {pat}")
            annoyed_score += _W_ANNOYED_WEAK

    for pat in _CONFUSION_PATTERNS:
        if re.search(pat, lower):
            signals.append(f"confused: {pat}")
            confused_score += _W_CONFUSED

    # Stylistic signals corroborate annoyance but never carry a level alone.
    if _count_caps(text) > 0.6 and len(text) > 20:
        signals.append("annoyed (style): caps emphasis")
        annoyed_score += _W_STYLE_CAPS

    if _count_punctuation_excess(text) >= 1:
        signals.append("annoyed (style): repeated punctuation")
        annoyed_score += _W_STYLE_PUNCT

    if sum(1 for w in lower.split() if w.strip(".,!?;:") in _NEGATIVE_WORDS) >= 3:
        signals.append("annoyed (style): negative word density")
        annoyed_score += _W_STYLE_NEGATIVE

    if escalate_score > 0:
        level = "escalate"
    elif annoyed_score >= _T_ANNOYED:
        level = "annoyed"
    elif confused_score >= _T_CONFUSED:
        level = "confused"
    else:
        level = "neutral"

    score = min(max(escalate_score, annoyed_score, confused_score), 1.0)

    return {
        "level": level,
        "signals": signals,
        "score": round(score, 2),
    }


def latest_user_text(session) -> str:
    """Return the text of the most recent candidate message in a session.

    ADK sessions expose ``events`` (not ``history``), each carrying a
    ``types.Content`` whose ``parts`` hold the text.
    """
    events = getattr(session, "events", None) or []
    for event in reversed(list(events)):
        if getattr(event, "author", None) != "user":
            continue
        content = getattr(event, "content", None)
        parts = getattr(content, "parts", None) or []
        text = "".join(getattr(p, "text", "") or "" for p in parts).strip()
        if text:
            return text
    return ""


def sentiment_callback(callback_context=None, llm_request=None) -> None:
    """ADK before_model_callback: detect sentiment and store it in state.

    Always returns None so it never blocks or rewrites the model call — it
    observes and records. The prompt reads ``state["sentiment"]`` to soften
    tone; an ``escalate`` level is also logged for human follow-up.
    """
    if callback_context is None:
        return None

    user_text = latest_user_text(getattr(callback_context, "session", None))
    if not user_text:
        return None

    result = detect_sentiment(user_text)

    state = getattr(callback_context, "state", None)
    if state is not None:
        state["sentiment"] = result

    if result["level"] == "escalate":
        logger.warning(
            "ESCALATION: sentiment=%.2f, signals=%s, msg=%r",
            result["score"], result["signals"], user_text[:100],
        )
    elif result["level"] != "neutral":
        logger.info(
            "Sentiment: %s (score=%.2f, signals=%s)",
            result["level"], result["score"], result["signals"],
        )

    return None