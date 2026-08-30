# Sazón Screener

AI screening agent for Grupo Sazón — a restaurant chain hiring delivery drivers across Spain (Madrid, Barcelona, Valencia, Seville) and Mexico (Mexico City, Guadalajara, Monterrey), ~45 locations, ~200 applications/week.

Built for the **Orbio FDE Technical Assignment** on Google ADK, scaffolded with [Nuvel](https://github.com/Folken2/nuvel).

## Deliverables

Mapped to the five deliverables in the assignment brief:

| Deliverable | Status | Where |
|---|---|---|
| **Git repository** with source code | ✅ | This repo |
| **Process design document** (Phase 1) | ✅ | **[`docs/phase-1-process-design.md`](docs/phase-1-process-design.md)** |
| **README** — setup, architecture, design decisions, improvements | ✅ | [Quickstart](#quickstart) · [Architecture](#architecture) · [Design decisions](#design-decisions) · [Potential improvements](#potential-improvements) |
| **Sample conversations** | ✅ | [`eval_results/`](eval_results/) — 10 verbatim transcripts · [paraphrased walkthrough](#sample-conversation) |
| **Demo video** (5–10 min) | ⏳ | _Link to be added before the presentation_ |

### Contents

[Requirements coverage](#requirements-coverage) · [Quickstart](#quickstart) · [Sample conversation](#sample-conversation) · [Architecture](#architecture) · [Design decisions](#design-decisions) · [Capabilities](#capabilities) · [Evaluation](#evaluation) · [Testing](#testing) · [Deployment](#deployment) · [Project layout](#project-layout) · [Scaling](#scaling-to-10k-candidatesweek) · [Potential improvements](#potential-improvements)


---

## Requirements coverage

### Core requirements (Phase 2)

| Requirement | Implementation |
|---|---|
| Language: Python | Python 3.11+; ADK agent package under [`sazon_screener/`](sazon_screener/) |
| LLM: your choice, justified | `openrouter/google/gemini-3.7-flash` — [rationale](#design-decisions) |
| Natural dialogue following Phase 1 design | `SKILL.md` encodes the Phase 1 flow as the agent's SOP; hot-reloaded |
| Structured JSON output, all screening fields | `save_screening_result` typed signature → [output record](#output-record) |
| Validation, graceful re-ask on invalid input | Two layers: per-stage conversational rules ([screening flow](#screening-flow)) and enforcement in `save_screening_result`, which rejects an out-of-area city, an unknown availability/schedule, an empty name, or negative experience and returns the allowed values so the agent re-asks instead of persisting a bad record. Eval 05 exercises ambiguous answers |
| Full conversation history | ADK session state; evals 08→09 resume the same session across a multi-day gap |
| Storage: conversations **and** extracted data | Conversations → `traces/conversations/*.json`; screenings → `data/screenings/*.json` |
| Post-conversation summary with key data points | Agent presents a summary for confirmation before saving; `save_screening_result` returns a formatted summary (name, status, city, availability, schedule, experience, start date, DQ reason) |
| Error handling, no crashes on unexpected input | 3 LiteLLM retries + 120s timeout; guardrail callbacks (exfil, command, no-progress, repeated-failure); 3-strike termination on inappropriate input (eval 07) |

### Bonus features

| Feature | Status | Notes |
|---|---|---|
| **Voice agent** (Great tier) | ✅ | Gemini Live API over WebSocket, barge-in supported — [details](#voice-interviews-gemini-live-api) |
| **Multi-language** ES/EN | ✅ | Detects and switches mid-conversation, tags the record. Code-switching (the extra credit) verified in eval 04 |
| **Sentiment analysis** | ✅ | Heuristic frustration/confusion/escalation detection on `before_model_callback` (every candidate message), written to session state and read back by the prompt as a tone instruction — `guardrails/sentiment_guard.py` |
| **Analytics** | ✅ | Completion funnel and drop-off by stage, average/median conversation duration, city split, DQ reasons, daily trends, cost — served at `/analytics` on the agent's own app ([details](#screening-analytics)) |
| **Re-engagement** | ✅ | `schedule_followup` tool + `cron/` scheduling and delivery; eval 08→09 covers the silent-then-return path |
| **Guardrails** | ✅ | Exfiltration, command injection, off-script, 3-strike inappropriate input — `guardrails/` |
| **Tests** | ✅ | 11-scenario conversation evals (10 with committed transcripts) + 112 unit tests + record/replay harness — [Evaluation](#evaluation), [Testing](#testing) |
| **Deployment design** | ◐ | Container + Railway config shipped ([Deployment](#deployment)); monitoring and scaling written up in [Scaling to 10K/week](#scaling-to-10k-candidatesweek) |
| **RAG over an FAQ base** | ✖ | Not implemented as retrieval. Job FAQs are answered from a table inside `SKILL.md` — correct at this corpus size, but it is prompt context, not RAG |
| **ATS integration design** | ✅ | Design only, no code — outbox delivery, field mapping, idempotency, retry/DLQ policy, GDPR + LFPDPPP handling: **[`docs/ats-integration.md`](docs/ats-integration.md)** |

---

## Quickstart

Requirements: Python 3.11+, an OpenRouter API key.

```bash
cd sazon-screener

# Using uv (recommended — faster)
uv venv && source .venv/bin/activate
uv pip install -r requirements.txt

# Or with standard pip
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env      # add your OPENROUTER_API_KEY, then edit
nuvel doctor              # diagnose the install

DEV_MODE=true python run_adk.py
```

Server starts on `http://localhost:8000`. `DEV_MODE=true` uses in-memory sessions (no database needed).

**Interactive web UI.** Serve ADK's built-in UI from this server:

```bash
ADK_WEB=true DEV_MODE=true python run_adk.py
```

Open http://localhost:8000/dev-ui/ and pick `sazon_screener` from the agent dropdown.

> `adk web .` also works and shows the same UI, but it is a **separate ADK entrypoint**: it
> never loads this project's `run_adk.py`, so it runs neither the cron scheduler nor the
> plugin chain (traces, cost guard, guardrails), and it keeps its own session store. Use
> `ADK_WEB=true python run_adk.py` whenever you want the UI *and* the rest of the system —
> see [Re-engagement](#re-engagement-scheduled-follow-ups).

**Endpoints:** `GET /health` (public), `POST /run_sse` (streaming, auth required when `API_KEY` is set).

---

## Sample conversation

Qualified candidate, paraphrased from eval transcripts (`01-happy-madrid`, `10-happy-cdmx`). It shows the full flow but is not a literal transcript of any single run — see [`eval_results/`](eval_results/) for verbatim output.

```
🤖  ¡Hola! Soy Lucía, la asistente virtual de selección de Grupo Sazón 🛵.
    ¿Me puedes dar tu nombre completo?

👤  Me llamo Javier Mendoza Ruiz

🤖  ¡Mucho gusto, Javier! ¿Tienes carné de conducir vigente?

👤  Sí, tengo el carné B

🤖  Perfecto 👍 ¿En qué ciudad vives?

👤  En Madrid, zona de Chamberí

🤖  ¡Genial! ¿Qué disponibilidad tienes: tiempo completo, medio tiempo,
    o fines de semana?

👤  Tiempo completo

🤖  ¿Y qué horario prefieres: mañana, tarde, noche, flexible?

👤  Prefiero mañanas

🤖  Anotado 🕐 ¿Tienes experiencia como repartidor?
    ¿Cuántos años y en qué plataforma?

👤  Dos años repartiendo con Glovo

    [salary question — agent answers from FAQ in 2 lines, returns to flow]

🤖  ¿Cuándo podrías empezar?

👤  El próximo lunes

🤖  Perfecto, déjame confirmar:
    📋 Javier Mendoza Ruiz · 🚗 Licencia: Sí · 📍 Madrid
    ⏰ Tiempo completo · 🕐 Mañana · 📦 2 años en Glovo · 📅 Lunes
    ¿Es correcto?

👤  Sí, todo correcto

    ┌─ tool call ─────────────────────────────────────────────┐
    │ save_screening_result(                                  │
    │   full_name="Javier Mendoza Ruiz",                      │
    │   has_drivers_license=True, city="Madrid",              │
    │   availability="full-time", preferred_schedule="morning",│
    │   delivery_experience_years=2.0,                        │
    │   delivery_platform="Glovo",                            │
    │   start_date="el próximo lunes",                        │
    │   disqualified=False, language="es")                    │
    └─────────────────────────────────────────────────────────┘

🤖  ¡Listo! Tu solicitud ha sido registrada. El equipo de RRHH
    revisará tu perfil y se pondrá en contacto. ¡Gracias! 🛵✨
```

---

## Architecture

```
  Candidate (Telegram / ADK web UI / HTTP)
                │
                ▼
  FastAPI  ──  run_adk.py
  · API-key middleware      · /health, /debug-info
  · Telegram gateway        · request-ID tracing
                │
                ▼
  Google ADK  ──  LlmAgent (sazon_screener/agent.py)
  · multi-turn session state   · FunctionTool schemas
  · SkillToolset (mtime hot-reload)  · before/after callbacks
                │
                ▼
  LiteLLM  ──  openrouter/google/gemini-3.7-flash
  · 3 retries on transient errors  · 120s timeout
                │
                ▼
  data/screenings/<timestamp>_<name>.json
```

ADK owns the conversation: session state, tool dispatch, plugin lifecycle. LiteLLM is the model-adapter layer — swap models via env var. OpenRouter is the gateway — one API key, any model.

### Key files

| File | Role |
|---|---|
| `sazon_screener/agent.py` | `LlmAgent` — model, instruction provider, tool list, guardrail callbacks. `LazySkillToolset` re-reads `SKILL.md` on mtime change (no restart). |
| `sazon_screener/prompt/instructions.py` | Identity prompt — persona name (`PERSONA_NAME`), tone, messaging style, language-switch rule, plus the per-turn date/time and sentiment blocks. Screening flow lives in `SKILL.md`. |
| `sazon_screener/skills/sazon-screener-flow/SKILL.md` | The screening SOP — 7 stages, validation, gates, edge cases, FAQ, output schema. |
| `sazon_screener/tools/save_screening.py` | `FunctionTool`. Typed signature → ADK derives the schema the model must fill. Writes one timestamped JSON file per screening. |
| `sazon_screener/config/llm.py` | `FAST_MODEL` / `REASONING_MODEL` as `LiteLlm` instances pointed at OpenRouter, plus retry and timeout config. |
| `run_adk.py` | FastAPI entrypoint. Mounts ADK app, API-key auth, health checks, Telegram gateway router. |

### Screening flow

Seven data-collection stages, two hard gates:

| # | Stage | Field | Validation | Gate |
|---|---|---|---|---|
| 1 | Nombre | `full_name` | Non-empty, first + last | — |
| 2 | Licencia | `has_drivers_license` | Yes/No — *No* ends the interview | **Yes** |
| 3 | Ciudad | `city` | Must be a service area; normalized to canonical name | **Yes** |
| 4 | Disponibilidad | `availability` | `full-time` / `part-time` / `weekends` | — |
| 5 | Horario | `preferred_schedule` | `morning` / `afternoon` / `evening` / `flexible` | — |
| 6 | Experiencia | `delivery_experience_years`, `delivery_platform` | Years as float (`0.5` = 6 months); platform nullable | — |
| 7 | Fecha inicio | `start_date` | Free text | — |

Wrapped by greeting at the start and summary+confirmation at the end. Both gates still call `save_screening_result` with `disqualified=True` and a reason.

Full rationale for stage ordering, branching, and edge-case handling is in [`docs/phase-1-process-design.md`](docs/phase-1-process-design.md).

### Output record

```json
{
  "screened_at": "2026-08-21T17:30:00+00:00",
  "full_name": "María López García",
  "has_drivers_license": true,
  "city": "Madrid",
  "availability": "full-time",
  "preferred_schedule": "morning",
  "delivery_experience_years": 1.5,
  "delivery_platform": "Glovo",
  "start_date": "1 de septiembre",
  "disqualified": false,
  "disqualification_reason": null,
  "language": "es"
}
```

Written to `data/screenings/20260821_173000_maría_lópez_garcía.json`.

Two artifacts are persisted per screening, as the brief requires:

| Artifact | Path | Written by |
|---|---|---|
| **Extracted data** — the structured record above | `data/screenings/<timestamp>_<name>.json` | `save_screening_result` |
| **Full conversation** — every turn, LLM request/response, tool call, latency, token counts | `traces/conversations/<session>.json` | `ConversationTraceWriter` via `TracePlugin` |

`save_screening_result` also returns a **post-conversation summary** — status (APTO / DESCALIFICADO), city, availability, schedule, experience, start date, and disqualification reason where applicable — which the agent shows the candidate for confirmation before the record is written.

### Prompt vs skill separation

`prompt/instructions.py` (62 lines): identity, tone, messaging style, language-switch rule. No screening flow details.

`skills/sazon-screener-flow/SKILL.md` (112 lines): the entire SOP — 7 stages, validation rules, gates, edge cases table, FAQ table, output schema. This is the single source of truth for how the interview runs.

**Why separate:** the skill is hot-reloaded on mtime change (no restart needed to tweak a gate or FAQ entry). The prompt stays small — identity and tone rarely change, and keeping them out of the skill avoids accidental edits to the agent's personality when adjusting screening logic.

The skill directory name (`sazon-screener-flow`) must match the `name` field in SKILL.md's YAML frontmatter — an ADK `SkillToolset` requirement. If they differ by one character, the agent won't load the skill.

---

## Design decisions

**Why Google ADK?** The screening problem is stateful multi-turn conversation producing a structured artifact — ADK's shape. Session state across turns is handled by the framework. `FunctionTool` derives its schema from the Python signature, so `save_screening_result`'s typed parameters *are* the output contract. Plugin/callback lifecycle means cost tracking, tracing, and guardrails live outside agent code. Rolling this by hand means rebuilding all three.

**Why `openrouter/google/gemini-3.7-flash`?** Spanish quality first — this agent is Spanish-first with English code-switching, and Gemini handles both natively. Cost: at ~$0.375/M input tokens, 200 screenings/week is sub-dollar. Latency: a candidate on Telegram expects a reply in seconds, not tens of seconds. Behind OpenRouter, swapping models is an env-var edit.

**Why JSON files for screening records?** The right amount of infrastructure for a screening demo is none. Files are `cat`-able, `jq`-able, diffable, and they make the output contract visible. Deliberately the wrong choice at scale: 200/week is ~10k records/year, at which point Postgres or a direct ATS push becomes appropriate. `save_screening_result` is the swap boundary — change the implementation, nothing else changes.

**Why a skill file instead of a longer prompt?** Screening logic changes far more often than agent personality, and it changes at a different altitude — a recruiter should be able to add an FAQ row or a service city without touching Python. Hot-reload makes that a file edit, not a deploy.

---

## Capabilities

### Multi-language code-switching

Spanish by default; switches to English if the candidate writes in English, and tags the record `language="en"`.

### Voice interviews (Gemini Live API)

When `STREAMING_ENABLED=true`, the server exposes a WebSocket at `/ws/{user_id}/{session_id}` for real-time spoken conversation with Lucía. The candidate can interrupt mid-response; transcripts flow both directions via Google's Live API.

**Requirements:** a **Google AI Studio API key** (free tier works) — https://aistudio.google.com. The Live API talks to Google directly; it does *not* use OpenRouter. Text chat continues to use `OPENROUTER_API_KEY`.

```bash
# .env
STREAMING_ENABLED=true
GOOGLE_API_KEY=your_google_ai_studio_key_here
```

```bash
STREAMING_ENABLED=true DEV_MODE=true python run_adk.py
```

> **Voice and text are mutually exclusive right now.** `STREAMING_ENABLED=true` swaps the
> root model to a Gemini Live model, because `LiteLlm` has no `connect()` and `run_live()`
> raises on an OpenRouter model. Live models don't serve `generateContent`, so while the
> flag is set, text chat — Telegram, `adk web`, and `run_convo_eval.py` — returns 404. Unset
> it for text runs; the server logs a warning at startup when it's on. Splitting this into
> two agent instances (text on `FAST_MODEL`, live on `LIVE_MODEL`) is the real fix.

**Testing:** open http://localhost:8000/static/test_client.html in Chrome, allow mic access, and speak. Audio is PCM 16 kHz input / 24 kHz output — format handled by the bundled test client.

**Model:** defaults to `gemini-3.1-flash-live-preview`. Live models rotate through preview → GA → deprecation relatively fast; on a model-not-found error, check https://ai.google.dev/gemini-api/docs/live for current model IDs.

### Re-engagement (scheduled follow-ups)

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
(`~/.nuvel/cron/jobs.json`, override with `NUVEL_CRON_DIR`).

**Enabling it.** All three are off by default:

```bash
# .env
NUVEL_CRON_ENABLED=1                                        # start the tick loop
NUVEL_CRON_TICK_SECONDS=60                                  # how often to check for due jobs
SESSION_SERVICE_URI=sqlite+aiosqlite:///./.adk/sessions.db  # one shared session store
```

`SESSION_SERVICE_URI` matters more than it looks. In `DEV_MODE` the ADK UI and the agent
runner each build their **own** in-memory session store, so a follow-up would wake up in an
empty conversation and re-ask the candidate's name. Pointing both at one sqlite file is what
makes "resume where we left off" actually work. In production this is your Postgres URI and
the same reasoning applies.

**The scheduler only runs inside `python run_adk.py`** — it starts from the FastAPI lifespan.
Jobs created under `adk web` are stored but never fire.

#### Try it yourself

```bash
# 1. Start the server with the UI, cron, and a shared session store.
#    A 10s tick keeps the demo snappy; 60s is the default.
NUVEL_CRON_ENABLED=1 ADK_WEB=true DEV_MODE=true \
  SESSION_SERVICE_URI="sqlite+aiosqlite:///./.adk/sessions.db" \
  NUVEL_CRON_TICK_SECONDS=10 python run_adk.py
```

Look for `cron: scheduler started (tick=10s)` in the log — if it is absent, the tick loop is
not running and nothing will fire.

```bash
# 2. Talk to the agent at http://localhost:8000/dev-ui/ and tell it you have to leave
#    ("me tengo que ir, te escribo luego"). The agent calls schedule_followup.

# 3. Watch the job land, then fire (default store: ~/.nuvel/cron)
curl -s localhost:8000/cron/jobs | python3 -m json.tool

# 4. Don't want to wait for the schedule? Make it due now:
curl -s -X POST localhost:8000/cron/jobs/<job_id>/run

#    (or create one from scratch, without going through a conversation:)
curl -s -X POST localhost:8000/cron/jobs -H 'Content-Type: application/json' \
  -d '{"name":"smoke","prompt":"Responde solo: OK","schedule":"30s","delivery":"local"}'

# 5. Read what the run produced — every run is written to disk, errors included
cat ~/.nuvel/cron/output/<job_id>/*.md
```

After the job fires, reload the session in the UI: the follow-up's messages are appended to
that same conversation.

**Delivery.** The job records an `origin` derived from the session id, so a Telegram
conversation gets a real message pushed to the candidate's chat. A **browser session has no
push channel** — a follow-up scheduled from the dev UI runs and appends to the session, but
nothing pops up on screen; you see it on reload. For a live "the message arrives by itself"
demo, use the Telegram gateway.

**Where to look when a job does nothing:**

| Symptom | Cause |
|---|---|
| No `cron: scheduler started` line | `NUVEL_CRON_ENABLED` unset, or you're running `adk web` |
| Job fires but the agent asks the candidate's name again | No shared session store (`SESSION_SERVICE_URI`) |
| Job fires, `last_error: null`, candidate never hears from it | `delivery: origin` with no origin — created straight through `POST /cron/jobs`, or scheduled from a browser session |
| `status: pending` and never runs | `NUVEL_CRON_HITL_CREATE=1` — confirm it with `POST /cron/jobs/{id}/confirm` |

### Telegram gateway

Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` in `.env`, expose the host, and point your bot's webhook at `/gateways/telegram`. Webhook secret validation is enforced.

### Sentiment guard

Heuristic detection of frustrated, confused, or abusive candidates
(`guardrails/sentiment_guard.py`) — no ML, no extra API call.

It runs on `before_model_callback`, so it sees **every** candidate message rather than only
the turns that happen to call a tool, and writes its reading to session state. The
instruction provider reads that state back and appends a tone instruction to the prompt:
re-phrase with concrete options when the candidate is confused, get shorter and more direct
when they are annoyed, offer a human handoff when they escalate. An `escalate` reading is
also logged for follow-up.

### Trace dashboard

Every agent interaction is recorded by the built-in `TracePlugin` as structured JSONL events — user messages, LLM requests with latency and token counts, tool calls with duration, errors, lifecycle. Files land in `./traces/` automatically.

```bash
nuvel dashboard                                   # web dashboard, port 8765
nuvel dashboard --port 8765 --source ./traces     # custom port or source
nuvel dashboard --demo                            # bundled demo data
```

CLI viewer over the same data:

```bash
nuvel traces list                # all runs
nuvel traces show <id>           # full event timeline
nuvel traces stats               # aggregate stats per agent
nuvel traces errors --recent 10  # tail recent errors
```

Auto-discovers `./traces/`, `generated-agents/*/traces/`, and `$TRACE_DIR`. Pass `--source` for custom paths.

### Screening analytics

The dashboard is served by the agent's own FastAPI app — one server to run, deploy, and
monitor, rather than a second process on its own port:

| Route | Serves |
|---|---|
| `GET /analytics` | Rendered dashboard — funnel, cities, duration, cost |
| `GET /analytics.json` | Computed metrics as JSON, for scripting or an external dashboard |

Both sit behind the same `API_KEY` middleware as the rest of the surface. For offline use
there is still a CLI:

```bash
python -m sazon_screener.analytics.report            # text report to stdout
python -m sazon_screener.analytics.report --html     # standalone HTML file
```

Metrics: total/qualified/disqualified, funnel drop-off by stage, **average and median
conversation duration**, average turns per conversation, city distribution, daily trends,
disqualification reasons, language split, and estimated cost from traces.

Duration comes from `traces/conversations/*.json`, where `ConversationTraceWriter` records
`total_duration_ms` per conversation. Runs that ended before the writer flushed are
excluded from the average rather than counted as zero, which would drag it down invisibly.

`nuvel dashboard` stays a separate local tool for inspecting raw trace events.

### Plugin chain

Cost guard (per-turn pricing), trace (JSONL), context window, guardrails (exfil / command / sentiment), reflection retry, and cache — all mounted through ADK's plugin lifecycle, outside agent code.

---

## Evaluation

`run_convo_eval.py` drives 11 scripted candidate personas through the real agent — real model calls, real tool invocations — and writes full transcripts plus tool calls to `eval_results/<scenario>.json`.

```bash
.venv/bin/python run_convo_eval.py              # all 11 scenarios
.venv/bin/python run_convo_eval.py 03-dq        # single scenario by id prefix
```

Score the generated traces afterwards:

```bash
nuvel eval score        # score all discovered traces; writes scored.jsonl
nuvel eval report       # per-agent summary with averages
nuvel eval worst -n 5   # worst-scoring runs
```

### Scenarios and results

From committed runs in [`eval_results/`](eval_results/). Transcripts are real model output — read them directly. They predate the rename from *Carlos* to *Lucía* and the storage-notice wording fix, so the agent introduces itself under the old name until the suite is re-run.

| # | Scenario | Outcome | Notes |
|---|---|---|---|
| 01 | Happy path, Madrid (ES) | ✅ Clean | Saved `disqualified=false`, city="Madrid" |
| 02 | Disqualified: no license | ✅ Clean | Saved `disqualified=true`, reason="No cuenta con licencia" |
| 03 | Disqualified: Zaragoza (outside area) | ✅ Clean | Saved `disqualified=true`, reason="Outside service area (Zaragoza)" |
| 04 | Language switch mid-flow (ES→EN) | ✅ Correct behavior | Agent switches to English on turn 3, reaches summary+confirmation. Scripted turns end before final confirm — harness limitation, agent behavior is correct. |
| 05 | Ambiguous answers | ✅ Clean | Agent re-prompts with concrete options, disqualifies at license gate after 3 ambiguous replies. Saved with correct reason. |
| 06 | Job questions mid-flow | ✅ Correct behavior | Agent answers salary/hours from FAQ, returns to screening. Scripted turns end before schedule resolution — harness limitation. |
| 07 | Inappropriate input (3-strike) | ✅ Clean | Terminates on strike 3 without calling `save_screening_result`. |
| 08 | Candidate leaves for days | ✅ Clean | Agent acknowledges departure politely, holds session state, no save. |
| 09 | Candidate returns (same session as 08) | ✅ Correct behavior | Agent resumes from availability question ("¿tiempo completo, medio tiempo...?"), reaches the summary. Confirm turn missing — harness limitation. |
| 10 | Happy path, CDMX (ES-MX) | ✅ Clean | "CDMX" normalized to "Mexico City", "Simón" (MX slang) handled. Resolved "en cuanto cierren esta semana" to a concrete date. Saved `disqualified=false`. |
| 11 | Frustrated candidate (confused → annoyed → escalate → recovery) | ⏳ Not yet run | Defined in the harness; no committed transcript. Exercises the sentiment guard end to end — see the calibration note below. |

**Gates verified:** Zaragoza → disqualified with service-area citation. No license → disqualified with polite farewell. 3-strike → terminates without save.

**Funnel:** stage marking now yields a real drop-off curve — Greeting 100% → License 100% →
City 75% → Availability 62.5% → Schedule/Experience/Start 50%.

**Sentiment calibration.** Writing scenario 11 exposed that `annoyed` was unreachable in
practice: every signal was worth 0.12 against a 0.35 threshold, so an explicit complaint
counted no more than a stray "!!" and it took three distinct phrases in one message to
register. The heuristic now scores each category separately and grades evidence:

| Signal | Weight | Rationale |
|---|---|---|
| Insult or legal threat | 0.70 | Escalates on its own |
| Explicit complaint ("ya te he dicho", "es una pérdida de tiempo") | 0.35 | One is enough — real annoyance rarely stacks phrases |
| Ambiguous phrasing ("otra vez", "ya dije") | 0.15 | "¿me lo repites otra vez?" is as often polite as annoyed |
| Confusion phrase | 0.30 | Scored in its own category, so stacked confusion no longer reads as annoyance |
| Caps / punctuation / negative density | 0.10–0.12 | Corroboration only; never carries a level alone |

Scenario 11 now exercises all four levels (`confused` → `annoyed` → `escalate` → recovery).
Replayed over the 64 real candidate turns in the committed transcripts, the new thresholds
flag exactly one — "no sé" in scenario 05, a genuine confusion — so the added sensitivity
costs no false positives.

**Session resume:** scenarios 08 and 09 share the same ADK session. Scenario 09 picks up where 08 left off — same candidate, same runner, state preserved across the gap. This confirms ADK session persistence works for multi-day interview flows.

Screening records land in `data/screenings/*.json` (gitignored) — one file per saved screening.

### Harness details

- Uses `InMemoryRunner` from ADK (no FastAPI layer, direct agent access).
- Each scenario is a list of candidate turn strings. Waits for the full agent response before sending the next turn.
- Extracts `function_call` events, separating `save_screening_result` calls from infrastructure calls (`load_skill`).
- Timed: `⏱ total Xs` printed at the end.

---

## Testing

```bash
# Everything — deterministic, no LLM calls, no cost
python -m pytest tests/ -v

# Record a golden conversation (requires OPENROUTER_API_KEY)
RECORD=true python -m pytest tests/test_agent.py -v -k test_golden_greeting
```

| File | Covers |
|---|---|
| `tests/test_analytics.py` | Duration/turn aggregation, conversation-trace loading, HTML rendering, and the `/analytics` routes via `TestClient` |
| `tests/test_harness_config.py` | The ADK `App` config built at boot — a malformed trigger pair here is a crash on startup, not a degraded feature |
| `tests/test_screening_tools.py` | Stage tracking per session, `save_screening_result` validation (including the out-of-area case that must still save), sentiment extraction from session events, and the prompt's time block |
| `tests/test_auth_compare.py` | Constant-time token comparison used by the API-key middleware, the Telegram webhook, and the voice WebSocket |
| `tests/test_agent.py` | Golden conversation via ADK record/replay |
| `tests/test_cron_wiring.py` | That the cron tick loop actually starts with the app (it must live in the lifespan — `@app.on_event` is ignored once ADK installs its own), that the recursion guard is scoped to the running job, that `ADK_WEB=true` serves the dev UI, and that our runner and ADK agree on the app name |
| `tests/test_cron_followup.py` | That a follow-up records where to deliver and which session to resume, and that it degrades gracefully with no tool context |
| `tests/test_plugin_contracts.py` | That every plugin's callbacks can be invoked with the arguments ADK actually passes — a signature mismatch aborts the whole agent run, and only at runtime |

Record mode uses ADK's built-in `RecordingsPlugin` to capture LLM requests/responses and tool calls to YAML under `tests/recordings/<test_name>/`. Replay mode uses `ReplayPlugin` to serve those recordings deterministically. If a recording file is missing, the test skips with a message rather than failing.

**Current state:** the record/replay infrastructure is wired and functional, but no golden recordings are committed — `tests/recordings/` is created on the first `RECORD=true` run. See [Potential improvements](#potential-improvements).

---

## Deployment

Containerized (`Dockerfile`, Python 3.12-slim) with a Railway config (`railway.json`) that builds from the Dockerfile, starts `python run_adk.py`, and health-checks `/health` with restart-on-failure.

```bash
docker build -t sazon-screener .
docker run --env-file .env -p 8000:8000 sazon-screener
```

**Before the first production deploy** (`DEV_MODE=false`):

- **Add `asyncpg`** to `requirements.txt`. `SESSION_SERVICE_URI` is normalized to
  `postgresql+asyncpg://`, and the driver is not currently installed — session storage will
  fail to connect without it. (`sqlalchemy`, `aiosqlite` and `greenlet` are already pinned.)
- **Session app name.** Sessions are keyed on `(app_name, user_id, session_id)` and the app
  name is `sazon_screener`, matching what the ADK UI uses. Rows written by an older build
  under `sazon-screener` will not be found; migrate or accept the reset.
- **Cron is opt-in per environment.** `NUVEL_CRON_ENABLED=1` only where you want follow-ups
  actually sent — with more than one replica, each runs its own tick loop. The file lock in
  `cron/storage.py` guards a shared filesystem, not separate containers, so either keep the
  scheduler on a single instance or move the job store to the database first.

Set `API_KEY` in any non-local environment — the middleware enforces it on `/run_sse` and `/analytics` when present, and leaves `/health` public.

One container serves the agent, the Telegram webhook, the voice WebSocket, and the analytics dashboard. There is no second service to deploy or monitor.

---

## Project layout

```
sazon-screener/
├── docs/phase-1-process-design.md   # Phase 1 deliverable — process design
├── docs/ats-integration.md          # ATS integration spec (design only)
├── run_adk.py                       # FastAPI entrypoint — auth, health, Telegram router
├── run_convo_eval.py                # 11-scenario conversation eval harness
├── eval_results/                    # Committed eval transcripts (10 JSON files)
├── Dockerfile · railway.json        # Container build + Railway deploy config
├── .env.example                     # OPENROUTER_API_KEY, DEV_MODE, TELEGRAM_*, …
├── AGENTS.md · CLAUDE.md            # Coding-agent guidance (Claude Code, Cursor)
│
├── sazon_screener/
│   ├── agent.py                     # LlmAgent + LazySkillToolset + guardrail/sentiment callbacks
│   ├── prompt/instructions.py       # Identity, tone, language rules
│   ├── skills/sazon-screener-flow/SKILL.md  # Screening SOP: stages, gates, FAQ, output schema
│   ├── soul/SOUL.md                 # Persona baseline
│   ├── tools/save_screening.py      # FunctionTool → data/screenings/*.json
│   ├── tools/mark_stage.py          # Track completed screening stages
│   ├── tools/schedule_followup.py   # Schedule re-engagement jobs
│   ├── config/llm.py                # LiteLlm → OpenRouter → gemini-3.7-flash
│   ├── gateways/                    # Telegram webhook, commands, voice transcription
│   ├── plugins/                     # Cost guard, trace, context window, cache, resilience, …
│   ├── guardrails/                  # exfil, command, sentiment, no-progress, repeated-failure
│   ├── analytics/                   # Metrics, renderers, and the /analytics routes
│   ├── memory/ · state/             # Profile, consolidation, session state, query cache
│   ├── cron/                        # Re-engagement scheduling and delivery
│   └── utils/                       # Date handling, resilience, credential comparison
│
├── tests/test_agent.py              # Record/replay golden conversation tests
├── tests/test_analytics.py          # Analytics computations + dashboard routes
├── tests/test_harness_config.py     # Boot-time App config guards
├── tests/test_screening_tools.py    # Tools, validation, sentiment, prompt time block
├── tests/test_auth_compare.py       # Credential comparison
├── static/test_client.html          # Voice test client (mic → WebSocket)
├── memory/AGENT_MEMORY.md           # Agent memory file
└── data/screenings/                 # Output. Created on first completed screening.
```

---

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

## Potential improvements

Known gaps, stated plainly:

- **No golden recordings committed.** The record/replay harness works, but CI has nothing to replay until a `RECORD=true` run is committed. Next: record the 3 gate scenarios and commit the YAML.
- **Eval harness truncates some flows.** Scenarios 04, 06, and 09 end before the final confirmation turn because the scripts are fixed-length, not because the agent stalls. Next: drive turns until the agent emits a tool call or a terminal message.
- **JSON-file storage.** Correct for a demo, wrong past ~10k records. `save_screening_result` is the single swap boundary to Postgres or a direct ATS push.
- **Sentiment detection is heuristic**, not model-based — cheap and predictable, but it will miss sarcasm and indirect frustration.
- **Voice and text can't run together.** `STREAMING_ENABLED=true` swaps the root model globally, so text chat breaks while voice is on. The fix is two agent instances sharing one prompt and toolset, selected per transport rather than per process.
- **Voice path is preview-tier.** Gemini Live model IDs rotate quickly; the deployment pins one via `LIVE_MODEL` and will need periodic bumps — the currently pinned `gemini-3.1-flash-live-preview` returns 404 and needs re-pointing.
- **FAQ answering is prompt context, not RAG.** A table in `SKILL.md` is the right call for a dozen questions, and it hot-reloads. Past a few hundred FAQ entries it stops fitting the context budget — that is the point to add retrieval, not before.
- **ATS integration is designed, not built.** [`docs/ats-integration.md`](docs/ats-integration.md) specifies it; the one code change it needs is a typed `disqualification_code` on `save_screening_result`, since free-text rejection reasons don't aggregate.
- **No local data retention policy.** Screening records and conversation traces accumulate indefinitely. Both contain personal data; a 90-day purge is the obvious next step ([rationale](docs/ats-integration.md#6-data-protection)).

---

Built by Mark Folken for the Orbio FDE Technical Assignment · Scaffolded with [Nuvel](https://github.com/Folken2/nuvel)
