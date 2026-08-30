# Re-engagement (scheduled follow-ups)

Candidates go quiet mid-screening. This is how the agent gets back to them
without a recruiter chasing anyone.

When a candidate goes quiet or says they'll be back later ("viajo mañana", "te escribo
luego"), the agent calls `schedule_followup`. That stores a job, and a background tick loop
later wakes it, runs the prompt **in the candidate's own session** so the conversation
history is intact, and delivers the reply back to the channel it came from.

**The agent has exactly one scheduling tool: `schedule_followup`.** It takes
`candidate_name`, `hours`, and a short `note`; it composes the resume prompt and records
**origin** (where to deliver) and **session** (which conversation to resume). It refuses to
run inside a follow-up run, so a re-engagement can't schedule its own re-engagement.

Job CRUD — list, inspect, pause, resume, force-run, delete — is an **operator** concern and
lives on the `/cron` HTTP routes, not in the model's toolset:

| Route | Does |
|---|---|
| `GET /cron/jobs` | list all jobs |
| `GET /cron/jobs/{id}` | one job, with `last_run_at` / `last_error` / output path |
| `POST /cron/jobs` | create a job directly (any schedule syntax: `30m`, `every 1h`, `0 9 * * *`, ISO) |
| `PATCH /cron/jobs/{id}` | change name, prompt, schedule, delivery, status |
| `POST /cron/jobs/{id}/run` | mark due now — fires on the next tick |
| `POST /cron/jobs/{id}/pause` · `/resume` · `/confirm` | state transitions |
| `DELETE /cron/jobs/{id}` | remove |

All of it — tool and routes — goes through one `CronService` and one store
(`~/.sazon/cron/jobs.json`, override with `SAZON_CRON_DIR`).

**Enabling it.** Two switches and a tuning knob — the switches are off by default, and the tick interval defaults to 60s:

```bash
# .env
SAZON_CRON_ENABLED=1                                        # start the tick loop
SAZON_CRON_TICK_SECONDS=60                                  # how often to check for due jobs
SESSION_SERVICE_URI=sqlite+aiosqlite:///./.adk/sessions.db  # one shared session store
```

`SESSION_SERVICE_URI` matters more than it looks. In `DEV_MODE` the ADK UI and the agent
runner each build their **own** in-memory session store, so a follow-up would wake up in an
empty conversation and re-ask the candidate's name. Pointing both at one sqlite file is what
makes "resume where we left off" actually work. In production this is your Postgres URI and
the same reasoning applies.

**The scheduler only runs inside `python run_adk.py`** — it starts from the FastAPI lifespan.
Jobs created under `adk web` are stored but never fire.

## Try it yourself

```bash
# 1. Start the server with the UI, cron, and a shared session store.
#    A 10s tick keeps the demo snappy; 60s is the default.
SAZON_CRON_ENABLED=1 ADK_WEB=true DEV_MODE=true \
  SESSION_SERVICE_URI="sqlite+aiosqlite:///./.adk/sessions.db" \
  SAZON_CRON_TICK_SECONDS=10 python run_adk.py
```

Look for `cron: scheduler started (tick=10s)` in the log — if it is absent, the tick loop is
not running and nothing will fire.

```bash
# 2. Talk to the agent at http://localhost:8000/dev-ui/ and tell it you have to leave
#    ("me tengo que ir, te escribo luego"). The agent calls schedule_followup.

# 3. Watch the job land, then fire (default store: ~/.sazon/cron)
curl -s localhost:8000/cron/jobs | python3 -m json.tool

# 4. Don't want to wait for the schedule? Make it due now:
curl -s -X POST localhost:8000/cron/jobs/<job_id>/run

#    (or create one from scratch, without going through a conversation:)
curl -s -X POST localhost:8000/cron/jobs -H 'Content-Type: application/json' \
  -d '{"name":"smoke","prompt":"Responde solo: OK","schedule":"30s","delivery":"local"}'

# 5. Read what the run produced — every run is written to disk, errors included
cat ~/.sazon/cron/output/<job_id>/*.md
```

After the job fires, reload the session in the UI: the follow-up's messages are appended to
that same conversation.

**Delivery.** The job records an `origin` derived from the session id, so a conversation
that arrived over a messaging channel can be pushed back to. A **browser session has no push
channel** — a follow-up scheduled from the dev UI runs and appends to the session, but
nothing pops up on screen; you see it on reload.

With no inbound messaging gateway in this build, `origin` resolves only for Slack (delivered
through Composio); `slack:<channel>` targets a channel directly, and `local` just writes the
run output to disk. Everything else about the follow-up — that it fires on time and resumes
the candidate's own conversation with history — works regardless of delivery.

**Where to look when a job does nothing:**

| Symptom | Cause |
|---|---|
| No `cron: scheduler started` line | `SAZON_CRON_ENABLED` unset, or you're running `adk web` |
| Job fires but the agent asks the candidate's name again | No shared session store (`SESSION_SERVICE_URI`) |
| Job runs but nothing is delivered (`last_error: no origin metadata stored on the job`) | `delivery: origin` with no origin recorded — created straight through `POST /cron/jobs` (which cannot set a session), or scheduled from a browser session |
| `status: pending` and never runs | `SAZON_CRON_HITL_CREATE=1` — confirm it with `POST /cron/jobs/{id}/confirm` |
