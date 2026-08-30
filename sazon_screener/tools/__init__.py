"""Tool surface for the screening agent.

``save_screening_result`` is the output contract; ``mark_screening_stage`` and
``schedule_followup`` support the analytics funnel and re-engagement. The
memory and halt bundles come from the shared agent scaffolding.

``schedule_followup`` is the agent's ONLY scheduling tool — cron job CRUD is
an operator concern, served by the ``/cron`` HTTP routes.
"""

from .memory_tools import memory_tool_list
from .halt_tools import halt_tool_list
from .save_screening import save_screening_tool
from .mark_stage import mark_stage_tool
from .schedule_followup import schedule_followup_tool


def get_tools() -> list:
    """Return the list of tools available to the agent."""
    tools: list = []
    tools.extend(memory_tool_list)
    tools.extend(halt_tool_list)
    tools.append(save_screening_tool)
    tools.append(mark_stage_tool)
    tools.append(schedule_followup_tool)
    return tools