"""FastAPI routes for the screening analytics dashboard.

Mounted on the agent's own FastAPI app so there is a single server to run,
deploy, and monitor — the dashboard lives next to the agent that produces
the data, behind the same ``API_KEY`` middleware as the rest of the surface.

``nuvel dashboard`` remains a separate local tool for raw trace inspection.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, JSONResponse

from .data_loader import compute_all
from .report import format_html

router = APIRouter(tags=["analytics"])

# Raw record arrays are large and are the trace viewer's job, not the
# dashboard's — the JSON endpoint serves computed metrics only.
_RAW_KEYS = ("screenings", "stages", "traces", "conversations")


@router.get("/analytics", response_class=HTMLResponse)
async def analytics_dashboard() -> HTMLResponse:
    """Rendered screening dashboard: funnel, cities, duration, cost."""
    return HTMLResponse(content=format_html(compute_all()))


@router.get("/analytics.json")
async def analytics_json() -> JSONResponse:
    """Computed metrics as JSON, for scripting or an external dashboard."""
    data: dict[str, Any] = compute_all()
    return JSONResponse(content={k: v for k, v in data.items() if k not in _RAW_KEYS})
