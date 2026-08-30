"""Every plugin in the chain must be callable by ADK.

ADK invokes plugin callbacks with a fixed keyword signature (see
``BasePlugin``). A plugin that declares a required keyword ADK never passes
raises ``TypeError`` at runtime — which aborts the whole agent run, not just
the plugin. That failure only surfaces on a real invocation, so it slipped
through every import-time check; this test pins the contract instead.
"""

import inspect
import sys
from pathlib import Path

import pytest
from google.adk.plugins.base_plugin import BasePlugin

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sazon_screener.harness import AgentHarness  # noqa: E402


def _overridden_callbacks():
    """Yield (plugin, callback_name) for every callback a plugin overrides."""
    for plugin in AgentHarness.get("sazon-screener").plugins:
        for name in dir(BasePlugin):
            if not name.endswith("_callback"):
                continue
            base = getattr(BasePlugin, name, None)
            impl = getattr(type(plugin), name, None)
            if impl is None or impl is base:
                continue
            yield plugin, name


@pytest.mark.parametrize(
    "plugin,callback",
    list(_overridden_callbacks()),
    ids=lambda v: v if isinstance(v, str) else type(v).__name__,
)
def test_plugin_callback_accepts_adk_arguments(plugin, callback):
    """The override must bind against the arguments ADK actually passes."""
    expected = inspect.signature(getattr(BasePlugin, callback))
    impl = inspect.signature(getattr(type(plugin), callback))

    adk_kwargs = {
        name: object()
        for name in expected.parameters
        if name != "self"
    }
    try:
        impl.bind(plugin, **adk_kwargs)
    except TypeError as exc:
        pytest.fail(
            f"{type(plugin).__name__}.{callback} cannot be called by ADK: {exc}\n"
            f"  ADK passes: {sorted(adk_kwargs)}\n"
            f"  impl declares: {sorted(k for k in impl.parameters if k != 'self')}"
        )
