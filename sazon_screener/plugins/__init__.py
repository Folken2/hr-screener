"""
Plugins for the agent.

Uses Google ADK's plugin system (BasePlugin) for cross-cutting concerns:
caching, tracing, and error recovery.

Pre-configured instances are exposed as module-level variables so that
``get_fast_api_app(extra_plugins=[...])`` can load them via dotted paths.
ADK's plugin loader checks ``isinstance(obj, BasePlugin)`` and uses
instances directly without re-instantiating.
"""

import os

from google.adk.plugins.context_filter_plugin import ContextFilterPlugin
from google.adk.plugins.reflect_retry_tool_plugin import (
    ReflectAndRetryToolPlugin,
    TrackingScope,
)
from google.adk.plugins.save_files_as_artifacts_plugin import (
    SaveFilesAsArtifactsPlugin,
)
from google.adk.cli.plugins.recordings_plugin import RecordingsPlugin
from google.adk.cli.plugins.replay_plugin import ReplayPlugin

from .cache_plugin import CachePlugin
from .console_logger_plugin import ConsoleLoggerPlugin
from .cost_guard_plugin import CostGuardPlugin
from .context_window_plugin import ContextWindowPlugin
from .tool_events import ToolEventsPlugin
from .resilience_plugin import ResiliencePlugin
from .cron_isolation_plugin import CronIsolationPlugin
from .memory_plugin import MemoryPlugin
from .session_activity_plugin import SessionActivityPlugin
from .trace_plugin import TracePlugin

from sazon_screener.guardrails import GuardrailsPlugin

# ── Pre-configured instances (importable as dotted paths by ADK) ─────

memory = MemoryPlugin()
# Records last-activity per session so the cron tick can find candidates
# who went quiet (see cron.scheduler.sweep_inactive_sessions).
session_activity = SessionActivityPlugin()
cost_guard = CostGuardPlugin()
context_window = ContextWindowPlugin()
trace = TracePlugin()
context_filter = ContextFilterPlugin(
    num_invocations_to_keep=int(os.getenv("CONTEXT_FILTER_KEEP", "10")),
)
console_logger = ConsoleLoggerPlugin()
tool_events = ToolEventsPlugin()
resilience = ResiliencePlugin()
# Long-horizon safety: halts runaway model/tool loops via a shared latch.
# Sits right after resilience so it observes tool outcomes retries produce.
guardrails = GuardrailsPlugin()
cron_isolation = CronIsolationPlugin()
cache = CachePlugin()
self_healing = ReflectAndRetryToolPlugin(
    name="self_healing",
    max_retries=3,
    throw_exception_if_retry_exceeded=False,
    tracking_scope=TrackingScope.INVOCATION,
)
save_files = SaveFilesAsArtifactsPlugin()
recordings = RecordingsPlugin()
replay = ReplayPlugin()

# Ordered list of dotted paths for get_fast_api_app(extra_plugins=...).
PLUGIN_PATHS = [
    "sazon_screener.plugins.memory",
    "sazon_screener.plugins.session_activity",
    "sazon_screener.plugins.cost_guard",
    "sazon_screener.plugins.context_window",
    "sazon_screener.plugins.trace",
    "sazon_screener.plugins.context_filter",
    "sazon_screener.plugins.console_logger",
    "sazon_screener.plugins.tool_events",
    "sazon_screener.plugins.resilience",
    "sazon_screener.plugins.guardrails",
    "sazon_screener.plugins.cron_isolation",
    "sazon_screener.plugins.cache",
    "sazon_screener.plugins.self_healing",
    "sazon_screener.plugins.save_files",
    "sazon_screener.plugins.recordings",
    "sazon_screener.plugins.replay",
]

# Same plugins as PLUGIN_PATHS, as instances rather than dotted import paths.
# Used by AgentHarness (harness.py) to build an App(plugins=...) directly,
# since App requires BasePlugin instances, not importable path strings.
PLUGIN_INSTANCES = [
    memory,
    session_activity,
    cost_guard,
    context_window,
    trace,
    context_filter,
    console_logger,
    tool_events,
    resilience,
    guardrails,
    cron_isolation,
    cache,
    self_healing,
    save_files,
    recordings,
    replay,
]

__all__ = [
    "MemoryPlugin",
    "CachePlugin",
    "ConsoleLoggerPlugin",
    "ToolEventsPlugin",
    "ResiliencePlugin",
    "CronIsolationPlugin",
    "TracePlugin",
    "ContextWindowPlugin",
    "GuardrailsPlugin",
    "PLUGIN_PATHS",
    "PLUGIN_INSTANCES",
]
