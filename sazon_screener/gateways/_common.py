"""Shared helpers for in-process messaging gateways.

Session-key composition, agent invocation and session bootstrap, used by the
Slack overlay and by the cron scheduler/delivery path.
"""

from __future__ import annotations

import hashlib
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.genai import types as genai_types

logger = logging.getLogger(__name__)


@dataclass
class OutboundAttachment:
    """An agent-side artifact outbound to the platform."""
    mime_type: str
    display_name: str
    data: bytes | None = None
    file_uri: str | None = None


@dataclass
class AgentReply:
    """Structured reply returned by `invoke_agent`."""
    text: str
    attachments: list[OutboundAttachment] = field(default_factory=list)


def session_key(platform: str, payload: dict[str, Any]) -> tuple[str, str]:
    """Compose (user_id, session_id) for an inbound platform event.

    See spec §6 for the policy table. Hybrid: thread-scoped in channels,
    user-scoped in DMs.

    Raises:
        ValueError: if `platform` is unknown.
    """
    if platform == "slack":
        team = payload.get("team_id") or payload.get("team", "unknown")
        user = payload.get("user", "anonymous")
        channel = payload.get("channel", "unknown")
        is_dm = payload.get("channel_type") == "im" or str(channel).startswith("D")
        if is_dm:
            return f"slack:{team}:{user}", f"slack:dm:{team}:{channel}"
        thread = payload.get("thread_ts") or payload.get("ts")
        return f"slack:{team}:{user}", f"slack:thread:{team}:{channel}:{thread}"

    raise ValueError(f"Unknown platform: {platform!r}")


def origin_from_session_id(session_id: str) -> dict[str, Any] | None:
    """Invert :func:`session_key`: recover delivery metadata from a session id.

    A scheduled job stores this so a later, unattended run can be delivered
    back to the conversation it was created in. Returns ``None`` for session
    ids that did not come from a gateway (e.g. ``cron:...``), in which case
    the job simply has no origin to deliver to.
    """
    parts = (session_id or "").split(":")
    if len(parts) < 3:
        return None
    platform, kind = parts[0], parts[1]
    if platform == "slack" and kind == "dm":
        return {"platform": "slack", "channel": parts[3]} if len(parts) > 3 else None
    if platform == "slack" and kind == "thread" and len(parts) > 3:
        return {"platform": "slack", "channel": parts[3]}
    return None


async def ensure_session(
    session_service: BaseSessionService,
    app_name: str,
    user_id: str,
    session_id: str,
) -> None:
    """Create the session if it does not already exist. Idempotent."""
    existing = await session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    if existing is None:
        await session_service.create_session(
            app_name=app_name, user_id=user_id, session_id=session_id, state={}
        )


async def invoke_agent(
    runner: Runner,
    user_id: str,
    session_id: str,
    text: str,
) -> AgentReply:
    """Run the agent in-process and return text + collected outbound artifacts.

    Reads three sources for outbound attachments on each non-user event:
      - `inline_data` parts (Blob)
      - `file_data` parts (FileData with file_uri)
      - `actions.artifact_delta` (loaded via runner.artifact_service if set)
    """
    parts: list[genai_types.Part] = [genai_types.Part(text=text)]
    new_message = genai_types.Content(role="user", parts=parts)

    texts: list[str] = []
    out_attachments: list[OutboundAttachment] = []
    seen_digests: set[bytes] = set()

    artifact_service = getattr(runner, "artifact_service", None)
    app_name = getattr(runner, "app_name", "")

    async for event in runner.run_async(
        user_id=user_id, session_id=session_id, new_message=new_message
    ):
        if getattr(event, "author", None) == "user":
            continue

        # Walk content parts.
        content = getattr(event, "content", None)
        for part in (getattr(content, "parts", None) or []):
            piece = getattr(part, "text", None)
            if piece:
                texts.append(piece)
            inline = getattr(part, "inline_data", None)
            if inline is not None and getattr(inline, "data", None):
                digest = hashlib.sha256(inline.data).digest()
                if digest not in seen_digests:
                    seen_digests.add(digest)
                    out_attachments.append(OutboundAttachment(
                        mime_type=inline.mime_type,
                        display_name=f"agent-output-{len(out_attachments) + 1}",
                        data=inline.data,
                    ))
            fdata = getattr(part, "file_data", None)
            if fdata is not None and getattr(fdata, "file_uri", None):
                out_attachments.append(OutboundAttachment(
                    mime_type=getattr(fdata, "mime_type", "") or "application/octet-stream",
                    display_name=getattr(fdata, "display_name", "") or "agent-file",
                    file_uri=fdata.file_uri,
                ))

        # Walk artifact_delta entries (saved via tool_context.save_artifact).
        actions = getattr(event, "actions", None)
        delta = getattr(actions, "artifact_delta", None) or {}
        if delta and artifact_service is None:
            logger.info(
                "Gateway: agent emitted %d artifact(s) but no artifact_service is configured; skipping.",
                len(delta),
            )
            continue
        for filename, version in delta.items():
            try:
                loaded = await artifact_service.load_artifact(
                    app_name=app_name,
                    user_id=user_id,
                    session_id=session_id,
                    filename=filename,
                    version=version,
                )
            except Exception:
                logger.exception("Gateway: load_artifact failed for %s@%s", filename, version)
                continue
            if loaded is None:
                continue
            inline = getattr(loaded, "inline_data", None)
            fdata = getattr(loaded, "file_data", None)
            if inline is not None and getattr(inline, "data", None):
                digest = hashlib.sha256(inline.data).digest()
                if digest in seen_digests:
                    continue
                seen_digests.add(digest)
                out_attachments.append(OutboundAttachment(
                    mime_type=inline.mime_type,
                    display_name=filename,
                    data=inline.data,
                ))
            elif fdata is not None and getattr(fdata, "file_uri", None):
                out_attachments.append(OutboundAttachment(
                    mime_type=getattr(fdata, "mime_type", "") or "application/octet-stream",
                    display_name=filename,
                    file_uri=fdata.file_uri,
                ))

    return AgentReply(
        text=texts[-1] if texts else "Agent did not return text.",
        attachments=out_attachments,
    )


def get_composio_client():
    """Lazy import: only used when the Slack overlay is active.

    Raises RuntimeError at construction time if COMPOSIO_API_KEY is unset,
    so misconfiguration fails loudly at server startup instead of silently
    at the first webhook delivery.
    """
    from composio import Composio
    api_key = os.environ.get("COMPOSIO_API_KEY")
    if not api_key:
        raise RuntimeError("COMPOSIO_API_KEY is required when the Slack gateway is active.")
    return Composio(api_key=api_key)
