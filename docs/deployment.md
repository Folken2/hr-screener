# Deployment

> **Status: configured, never deployed.** The container and Railway config are
> internally consistent and the health-check path exists, but no production run has
> happened — treat this section as a deployment *design*, not a proven runbook.


Containerized (`Dockerfile`, Python 3.12-slim) with a Railway config (`railway.json`) that builds from the Dockerfile, starts `python run_adk.py`, and health-checks `/health` with restart-on-failure. `gcc` is installed only to build wheels and purged in the same layer, so it never ships; the image runs as a non-root `appuser` (uid 10001).

```bash
docker build -t sazon-screener .
docker run --env-file .env -p 8000:8000 sazon-screener
```

**Before the first production deploy** (`DEV_MODE=false`):

- **Postgres driver.** `SESSION_SERVICE_URI` is normalized to `postgresql+asyncpg://`, so
  `asyncpg` must be installed — it is pinned in `requirements.txt` alongside `sqlalchemy`,
  `aiosqlite` and `greenlet`.
- **Session app name.** Sessions are keyed on `(app_name, user_id, session_id)` and the app
  name is `sazon_screener`, matching what the ADK UI uses. Rows written by an older build
  under `sazon-screener` will not be found; migrate or accept the reset.
- **Cron is per environment, and `.env.example` is not one.** The local template ships
  `SAZON_CRON_ENABLED=1`, but production reads its env from Railway/Docker, so set it
  `1` only where you want follow-ups actually sent — with more than one replica, each runs
  its own tick loop. The file lock in `cron/storage.py` guards a shared filesystem, not
  separate containers, so either keep the scheduler on a single instance or move the job
  store to the database first.

Set `API_KEY` in any non-local environment. The middleware then protects **everything** except `/`, `/health` and `/favicon.ico` — including `/cron`, `/debug-info`, `/analytics` and the voice WebSocket — and disables the OpenAPI docs unless `DOCS_ENABLED=true`.

One container serves the agent, the voice WebSocket, the cron scheduler and the analytics dashboard. There is no second service to deploy or monitor.

## Scaling to 10K candidates/week

Today's design targets ~200/week. At 50× that volume the bottlenecks move, in this order:

| Layer | Breaks at scale because | Change |
|---|---|---|
| **Storage** | One JSON file per screening — ~500k files/year, no query path | Postgres behind `save_screening_result`; the tool signature is the contract, so nothing above it changes |
| **Sessions** | `DEV_MODE` in-memory sessions die with the process | ADK's database session service; already the non-dev path |
| **Model cost** | ~10 turns × 10k/week. Still modest on Flash, but no longer a rounding error | Prompt-cache the system prompt and `SKILL.md` (static across every screening); the cost-guard plugin already meters per turn |
| **Throughput** | Single FastAPI process | Stateless containers behind a load balancer — sessions live in the DB, not the process; Railway config already health-checks `/health` |
| **Recruiter handoff** | Humans reading JSON files does not survive 10k/week | Push qualified candidates straight to the ATS; recruiters see only the qualified queue |
| **Observability** | JSONL traces on local disk | Ship traces to a hosted sink; the funnel and drop-off metrics already exist and become the operational dashboard |

The architecture holds up because the volume-sensitive parts are already isolated behind seams: storage behind one tool, model behind an env var, and cost/tracing/guardrails in the plugin chain rather than in agent code.

---
