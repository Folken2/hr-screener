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

**Already enabled.** `.env.example` ships these three live, so a fresh `cp .env.example .env`
has follow-ups working. They are listed here because they are the ones to change or comment
out — not because you need to add them:

```bash
# .env
SAZON_CRON_ENABLED=1                                        # start the tick loop
SAZON_CRON_TICK_SECONDS=60                                  # how often to check for due jobs
SESSION_SERVICE_URI=sqlite+aiosqlite:///./.adk/sessions.db  # one shared session store
```

Production is the exception: it reads its env from the platform, not this file, so cron
stays a deliberate per-environment choice there ([deployment](deployment.md)).

`SESSION_SERVICE_URI` matters more than it looks. In `DEV_MODE` the ADK UI and the agent
runner each build their **own** in-memory session store, so a follow-up would wake up in an
empty conversation and re-ask the candidate's name. Pointing both at one sqlite file is what
makes "resume where we left off" actually work. In production this is your Postgres URI and
the same reasoning applies.

**The scheduler only runs inside `python run_adk.py`** — it starts from the FastAPI lifespan.
Jobs created under `adk web` are stored but never fire.

### Two triggers

| Trigger | Fires when | Set up by |
|---|---|---|
| **Announced absence** | the candidate says they'll be away ("viajo mañana, te escribo luego") | the agent calls `schedule_followup` mid-conversation |
| **Inactivity** | the candidate simply stops replying for N minutes | the cron tick sweeps quiet sessions — on via `SAZON_INACTIVITY_ENABLED` |

The inactivity sweep needs an activity trail, so `SessionActivityPlugin` stamps each session
on every turn (`data/sessions/activity.json`). Each tick, sessions quiet longer than the
threshold become ordinary cron jobs carrying the session to resume — inheriting the job
store, delivery and output capture rather than growing a second execution path.

```bash
SAZON_INACTIVITY_ENABLED=1           # live in .env.example
SAZON_INACTIVITY_MINUTES=30          # idle threshold; 1-2 for a demo
SAZON_INACTIVITY_MAX_ATTEMPTS=1      # nudges per candidate
SAZON_INACTIVITY_ABANDON_HOURS=48    # past this, mark abandoned instead of chasing
SAZON_INACTIVITY_QUIET_HOURS=22-8    # do-not-disturb, in Europe/Madrid
```

What stops it running away:

- **The agent's own follow-up does not count as activity.** It goes through the same runner,
  so `after_run_callback` fires for it too — stamping the session there would reset the
  attempts budget and queue another nudge every tick, forever. The plugin checks the cron
  isolation marker and skips. A live run caught this: one quiet session produced a second
  job before the guard existed.
- **A saved screening disarms both paths.** `save_screening` calls `close_session`, taking
  the session out of this sweep, *and* `CronService.cancel_for_session`, which flips any
  follow-up still armed for that session to `cancelled`. The second half matters because an
  announced-absence job is fired on `status == "active"` alone — without it, a candidate who
  said "viajo mañana", came back, and finished the screening would still be asked to resume
  two days later. Marked `cancelled`, not deleted, so the planned follow-up stays visible in
  `jobs.json`.
- **Quiet hours** are evaluated in `Europe/Madrid` — one reference zone, because the record
  has no city until the city stage completes and a nudge is most useful before then. A v1
  limitation: a Monterrey candidate is judged on Spanish clock time.
- **Past the abandon cutoff** the session is marked `abandoned`, not messaged.

**In the dev UI there is no push channel**, so the follow-up runs *inside the candidate's own
session* and appears when you reload it — which is how the demo shows it. A gateway-backed
session (Slack) delivers outward instead.

## Try it yourself

```bash
# 1. Start the server. Cron, the UI and the shared session store are already on
#    from .env; the only override is a 10s tick to keep the demo snappy.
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
| `status: cancelled` | the candidate's screening was saved — the follow-up was disarmed on purpose. `POST /cron/jobs/{id}/resume` re-arms it |
