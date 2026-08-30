"""
Custom entrypoint to start ADK with session service using .env.

Usage:
  Development mode (in-memory):
    1) Set DEV_MODE=true in .env or environment
    2) Run: python run_adk.py

  Production mode (database):
    1) Ensure .env contains SESSION_SERVICE_URI (and optionally AGENTS_DIR)
    2) Run: python run_adk.py
"""

import os
import socket
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from google.adk.cli.fast_api import get_fast_api_app
from sazon_screener.config.logging import setup_logging, generate_request_id, request_id_var
from sazon_screener.utils.auth import constant_time_equals

# Optional: load .env automatically if python-dotenv is installed.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ModuleNotFoundError:
    pass


# ── API Key Authentication Middleware ────────────────────────────────


class APIKeyMiddleware(BaseHTTPMiddleware):
    """
    Bearer token / API key authentication for agent endpoints.

    Public: ``/`` (agent info), ``/health`` and ``/favicon.ico``.

    Everything else requires auth, including ``/docs``, ``/openapi.json``,
    ``/debug-info`` and ``/analytics``.
    """

    PUBLIC_PREFIXES = ("/health", "/favicon.ico")

    def __init__(self, app, api_key: str):
        super().__init__(app)
        self.api_key = api_key

    async def dispatch(self, request: Request, call_next):
        path = request.url.path

        # Public endpoints — no auth required
        if path == "/" or any(path.startswith(p) for p in self.PUBLIC_PREFIXES):
            return await call_next(request)

        # Check Authorization header
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]
        else:
            # Also accept X-API-Key header
            token = request.headers.get("X-API-Key", "")

        if not constant_time_equals(token, self.api_key):
            return JSONResponse(
                status_code=401,
                content={"error": "Unauthorized", "message": "Invalid or missing API key"},
            )

        return await call_next(request)


# ── Request ID Middleware ────────────────────────────────────────────


class RequestIDMiddleware(BaseHTTPMiddleware):
    """Attach a unique request_id to each request for log tracing."""

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID", generate_request_id())
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response


# ── Health Check ────────────────────────────────────────────────────


def add_endpoints(app: FastAPI) -> None:
    """Add health check and debug endpoints."""

    @app.get("/health")
    async def health_check():
        """Health check endpoint."""
        return JSONResponse(content={
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "service": "sazon-screener",
            "status": "healthy",
        })

    @app.get("/debug-info")
    async def debug_info():
        """Debug information for networking troubleshooting."""
        local_ips = []
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                ip = info[4][0]
                if ip not in local_ips:
                    local_ips.append(ip)
        except Exception as e:
            local_ips = [f"Error: {e}"]

        return JSONResponse(
            content={
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "environment": {
                    "PORT": os.environ.get("PORT", "not set"),
                    "HOST": os.environ.get("HOST", "not set"),
                    "DEV_MODE": os.environ.get("DEV_MODE", "not set"),
                    "LOG_FORMAT": os.environ.get("LOG_FORMAT", "text"),
                },
                "network": {
                    "hostname": socket.gethostname(),
                    "local_ips": local_ips,
                },
                "python": {"version": sys.version, "platform": sys.platform},
            }
        )

    @app.get("/")
    async def root():
        return JSONResponse(
            content={
                "message": "sazon-screener API",
                "endpoints": {
                    "/health": "Health check",
                    "/debug-info": "Debug information",
                    "/list-apps": "List available agents",
                    "/run/": "Non-streaming agent execution (POST)",
                    "/run_sse/": "Streaming agent execution (POST)",
                },
            }
        )

    print("[ADK] Endpoints added: /health, /debug-info, /")


# ── Plugin Chain ─────────────────────────────────────────────────────
# Plugins are pre-configured instances in sazon_screener.plugins.
# AgentHarness (harness.py) is the single place that wires them into
# Runners/Apps and exposes extra_plugins for get_fast_api_app.


# The ADK web UI derives the app name from the agent package directory
# (``sazon_screener``) and keys sessions on (app_name, user_id, session_id).
# Our runner MUST use the same string, or a cron follow-up resumes a
# different — empty — session than the one the conversation happened in.
APP_NAME = "sazon_screener"


# ── Lifespan ─────────────────────────────────────────────────────────
#
# Startup/shutdown work MUST live in a lifespan, not ``@app.on_event``.
# ADK builds its FastAPI app with its own lifespan (``api_server.py``), and
# Starlette ignores on_event handlers whenever a lifespan is present — so
# those hooks never fired and the cron tick loop never started.


async def _start_cron_scheduler(app: FastAPI) -> None:
    """Start the cron tick loop if ``SAZON_CRON_ENABLED`` opts in."""
    from sazon_screener.cron import scheduler as cron_scheduler

    if not cron_scheduler.is_enabled():
        return
    # Reuse the app's runner if one was already built. Otherwise
    # build one via AgentHarness (the singleton) so it shares the same
    # session/artifact services and plugin chain as everything else.
    if not getattr(app.state, "runner", None):
        try:
            from sazon_screener.agent import root_agent as _cron_root
            from sazon_screener.harness import AgentHarness
            app.state.app_name = getattr(app.state, "app_name", APP_NAME)
            _harness = AgentHarness.get(app.state.app_name)
            # Wire OrgMemoryService when a memory DB is configured; None
            # (markdown fallback) otherwise.
            _mem = await _harness.memory_service()
            app.state.runner = _harness.build_runner(
                agent=_cron_root, memory_service=_mem,
            )
        except Exception:
            import logging as _lg
            _lg.getLogger(__name__).exception(
                "[cron] failed to build scheduler runner; scheduler disabled"
            )
            return
    invoker = cron_scheduler.make_default_invoker(
        runner=app.state.runner, app_name=app.state.app_name,
    )
    cron_scheduler.start_scheduler(invoker)


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    """Start/stop the cron scheduler around the server's lifetime."""
    from sazon_screener.cron import scheduler as cron_scheduler

    await _start_cron_scheduler(app)
    try:
        yield
    finally:
        await cron_scheduler.stop_scheduler()


# ── Main ─────────────────────────────────────────────────────────────


def build_app() -> FastAPI:
    """Build the fully wired FastAPI app (no server started).

    Split out of :func:`main` so tests can boot the real app — including its
    lifespan — without running uvicorn.
    """
    agents_dir = os.getenv("AGENTS_DIR", ".")
    dev_mode = os.getenv("DEV_MODE", "false").lower() in ("true", "1", "yes")
    streaming_enabled = os.getenv("STREAMING_ENABLED", "false").lower() in ("true", "1", "yes")
    port = int(os.getenv("PORT", "8000"))

    print(f"[ADK] Starting server: PORT={port}, DEV_MODE={dev_mode}, STREAMING={streaming_enabled}")

    # One app for both modes. Voice used to build a bare FastAPI app of its
    # own, which meant /dev-ui/ did not exist while STREAMING_ENABLED=true —
    # but the dev UI's microphone is how a voice screening is actually run.
    # Now the ADK app is always the base and the voice WebSocket mounts onto
    # it, so text and voice share one server, one UI and one plugin chain.
    from sazon_screener.harness import AgentHarness

    harness = AgentHarness.get(APP_NAME)
    print(f"[ADK] {'STREAMING + ' if streaming_enabled else ''}"
          f"{'DEVELOPMENT' if dev_mode else 'PRODUCTION'} mode "
          f"({'in-memory' if dev_mode else 'database'} sessions)")
    app = get_fast_api_app(
        lifespan=app_lifespan,
        agents_dir=agents_dir,
        session_service_uri=harness.session_service_uri,
        session_db_kwargs=harness.session_db_kwargs,
        artifact_service_uri=harness.artifact_service_uri,
        use_local_storage=not dev_mode,
        # ADK_WEB=true serves ADK's built-in dev UI at /dev-ui/ from THIS
        # server — so the UI, the voice socket and the cron scheduler share
        # one process. (`adk web` runs neither our lifespan nor cron.)
        web=os.getenv("ADK_WEB", "false").lower() in ("true", "1", "yes"),
        a2a=False,
        host="",
        port=port,
        url_prefix=None,
        reload_agents=True,
        extra_plugins=harness.extra_plugins,
    )

    app.router.redirect_slashes = False

    # Middleware (order matters: outermost first)
    app.add_middleware(RequestIDMiddleware)

    api_key = os.getenv("API_KEY")
    if api_key:
        app.add_middleware(APIKeyMiddleware, api_key=api_key)
        # Disable Swagger/OpenAPI docs in production unless explicitly enabled
        if not os.getenv("DOCS_ENABLED", "").lower() in ("true", "1", "yes"):
            app.openapi_url = None
            app.docs_url = None
            app.redoc_url = None
            print("[ADK] API docs disabled (set DOCS_ENABLED=true to enable)")
        print("[ADK] API key authentication enabled")
    else:
        print("[ADK] WARNING: No API_KEY set — endpoints are unauthenticated")

    add_endpoints(app)
    app.state.app_name = APP_NAME
    from sazon_screener.agent import root_agent as _root
    from sazon_screener.harness import AgentHarness
    # AgentHarness is the one place session/artifact services and
    # plugins are built; the HTTP runner shares it with the
    # cron fallback runner (see below) since it's a singleton.
    _harness = AgentHarness.get(app.state.app_name)
    app.state.runner = _harness.build_runner(agent=_root)

    # ── Voice (Gemini Live) ──────────────────────────────────────────
    # The dev UI's mic drives ADK's own runner; this WebSocket is the
    # direct path used by static/test_client.html and any custom client.
    # `root_agent` already carries LIVE_MODEL when STREAMING_ENABLED=true
    # (see agent.py), so both share one live-capable agent.
    if streaming_enabled:
        from fastapi.staticfiles import StaticFiles
        from sazon_screener.streaming import mount_streaming

        mount_streaming(app, app.state.runner, _harness.session_service, APP_NAME)
        static_dir = Path(__file__).parent / "static"
        if static_dir.is_dir():
            app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
            print(f"[ADK] Voice: mic in /dev-ui/, raw client at /static/test_client.html")

    # ── Analytics dashboard ──────────────────────────────────────────
    # Screening metrics are served by this same app at /analytics rather
    # than a second process on its own port.
    from sazon_screener.analytics.routes import router as analytics_router
    app.include_router(analytics_router)

    # ── Cron scheduling ──────────────────────────────────────────────
    # Always mount the /cron HTTP routes (CRUD over jobs.json). The
    # background tick loop is opt-in via SAZON_CRON_ENABLED=1.
    # The tick loop itself is started by ``app_lifespan``.
    from sazon_screener.cron.routes import router as cron_router
    app.include_router(cron_router)

    return app


def main() -> None:
    # Initialize structured logging
    setup_logging()

    app = build_app()
    port = int(os.getenv("PORT", "8000"))
    print(f"[ADK] Server ready: http://0.0.0.0:{port}")
    uvicorn.run(app, host="", port=port)


if __name__ == "__main__":
    main()
