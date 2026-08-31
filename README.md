# Sazón Screener

An AI agent that screens delivery-driver candidates for Grupo Sazón, a restaurant chain
hiring across Spain and Mexico. It runs a seven-stage interview over chat or voice, in
Spanish or English, disqualifies candidates who don't meet the bar, and writes a structured
record for the recruiting team.

Built on Google ADK for the Orbio FDE technical assignment.

## What it does

Seven stages, in order: name → driving licence → city → availability → preferred schedule →
delivery experience → start date. It disqualifies on a missing licence or a city outside the
seven service areas, answers pay and hours questions from an FAQ without losing its place,
and re-asks when an answer is ambiguous.

Each completed screening writes `data/screenings/<date>_<name>.json` plus a conversation
trace. Eleven verbatim transcripts — including the disqualification, code-switching and
re-engagement paths — are in [`eval_results/`](eval_results/).

## Quickstart

Python 3.11+ and an OpenRouter API key ([openrouter.ai/keys](https://openrouter.ai/keys)).

```bash
uv venv && source .venv/bin/activate      # or: python3 -m venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt        # or: pip install -r requirements.txt

cp .env.example .env                      # then add your OPENROUTER_API_KEY

ADK_WEB=true DEV_MODE=true python run_adk.py
```

Open **http://localhost:8000/dev-ui/** and pick `sazon_screener` from the dropdown. That's a
full screening — chat with it as a candidate would.

`DEV_MODE=true` keeps sessions in memory, so no database is needed.

## Setup

### Text (default)

One key, one command. `.env` needs:

```bash
OPENROUTER_API_KEY=sk-or-...
DEV_MODE=true
```

```bash
ADK_WEB=true DEV_MODE=true python run_adk.py     # UI at /dev-ui/ + API
DEV_MODE=true python run_adk.py                  # API only
```

Endpoints: `GET /health` (public), `POST /run_sse` (streaming), `GET /analytics`,
`GET /cron/jobs`. Set `API_KEY` in `.env` to require a Bearer token on everything except
`/health`.

> `adk web .` shows the same UI but is a separate ADK entrypoint — it doesn't load this
> project's `run_adk.py`, so it runs neither the cron scheduler nor the plugin chain
> (tracing, cost guard, guardrails). Prefer `ADK_WEB=true python run_adk.py`.

### Voice (Gemini Live)

Voice talks to Google directly, **not** through OpenRouter, so it needs a Google AI Studio
key ([aistudio.google.com](https://aistudio.google.com)). Add to `.env`:

```bash
STREAMING_ENABLED=true
GOOGLE_API_KEY=...
```

```bash
STREAMING_ENABLED=true ADK_WEB=true DEV_MODE=true python run_adk.py
```

Same UI as text: open **http://localhost:8000/dev-ui/**, pick `sazon_screener`, and use the
**microphone** button. Allow mic access when Chrome asks.

> Use the mic, not the text box. `STREAMING_ENABLED=true` swaps the root model to a Live
> model, which serves audio but not text — so speaking works while *typing* in the dev UI
> returns 404, as does `run_convo_eval.py`. Unset the flag for text runs.
> [Details](docs/capabilities.md#voice-interviews-gemini-live-api).

`static/test_client.html` is a bare WebSocket client kept for debugging the raw audio
stream (PCM 16 kHz in / 24 kHz out); the dev UI is the normal way in.

### Scheduled follow-ups

On out of the box — `.env.example` ships the switches live, so a `cp .env.example .env`
gives you both triggers: a candidate who *announces* an absence, and one who just goes
quiet. Nothing to enable.

```bash
SAZON_CRON_ENABLED=1                                         # tick loop
SAZON_CRON_TICK_SECONDS=60                                   # 10 for a demo
SESSION_SERVICE_URI=sqlite+aiosqlite:///./.adk/sessions.db   # so a follow-up resumes the real conversation
SAZON_INACTIVITY_ENABLED=1                                   # follow up candidates who just go quiet
# SAZON_INACTIVITY_MINUTES=30                                # 1-2 for a demo
```

The tick loop only runs inside `run_adk.py` — `adk web` stores jobs but never fires them.
Comment out `SAZON_CRON_ENABLED` to stop automatic execution while keeping the `/cron`
routes and the `schedule_followup` tool. [Details](docs/re-engagement.md).

## Commands

```bash
# ── Run ───────────────────────────────────────────────────────────────
ADK_WEB=true DEV_MODE=true python run_adk.py   # server + web UI at :8000/dev-ui/
STREAMING_ENABLED=true DEV_MODE=true python run_adk.py   # voice mode

# ── Test ──────────────────────────────────────────────────────────────
python -m pytest tests/ -q                     # 182 tests, no LLM calls, no cost
python -m pytest tests/ -v                     # verbose
RECORD=true python -m pytest tests/test_agent.py -k golden   # record a golden conversation

# ── Eval (real model, costs money) ────────────────────────────────────
python run_convo_eval.py                       # all 19 scenarios → eval_results/
python run_convo_eval.py 03                    # one scenario by id prefix
nuvel eval score                               # score the generated traces
nuvel eval report                              # per-agent summary
nuvel eval worst -n 5                          # worst-scoring runs

# ── Traces dashboard ──────────────────────────────────────────────────
nuvel dashboard                                # web dashboard on :8765
nuvel dashboard --port 8765 --source ./traces  # custom port / source
nuvel dashboard --demo                         # bundled demo data
nuvel traces list                              # every run
nuvel traces show <id>                         # full event timeline
nuvel traces stats                             # aggregate stats per agent
nuvel traces errors --recent 10                # tail recent errors
nuvel doctor                                   # diagnose the install

# ── Screening analytics ───────────────────────────────────────────────
open http://localhost:8000/analytics           # funnel, duration, cost (server running)
python -m sazon_screener.analytics.report      # same numbers, text, offline
python -m sazon_screener.analytics.report --html --output report.html

# ── Scheduled follow-ups ──────────────────────────────────────────────
curl -s localhost:8000/cron/jobs | python3 -m json.tool   # list jobs
curl -s -X POST localhost:8000/cron/jobs/<id>/run         # fire one now
cat ~/.sazon/cron/output/<id>/*.md                        # what a run produced
```

## How it works

A single ADK `LlmAgent` on `gemini-3.7-flash` (via OpenRouter), with the screening procedure
supplied as a **skill** rather than baked into the prompt:

| Where | Holds |
|---|---|
| `prompt/instructions.py` | Identity, tone, language rules — who Lucía is |
| `skills/sazon-screener-flow/SKILL.md` | The seven-stage flow, validation, FAQ — what she does |
| `tools/save_screening.py` | The output contract: a typed signature that rejects bad records |
| `run_adk.py` | FastAPI entrypoint — auth, health, analytics, cron routes, scheduler lifespan |

Splitting the two means the screening procedure can change without touching the agent's
voice, and it hot-reloads between turns. Validation lives in the tool signature, not only in
the prompt, so an out-of-area city or an unknown availability can't be persisted even if the
model is talked into it.

Around that sit a plugin chain (tracing, cost guard, context window, guardrails) and a
handful of capabilities: voice, re-engagement, and analytics.

→ [Architecture](docs/architecture.md) for the request path, key files, screening flow and
the output record.

## Testing

182 automated tests run without a model, a key or a network call — validation, cron wiring,
inactivity rules, plugin contracts, pricing, analytics, sentiment calibration. On top of that, 19 conversation
scenarios drive the real agent end to end: eleven cooperative, eight adversarial
(derailment, prompt injection, self-contradiction, refusal, data extraction, language
chaos, junk input, unsolicited PII). Every transcript is committed in
[`eval_results/`](eval_results/).

Commands are in [Commands](#commands) above.

→ [Evaluation](docs/evaluation.md) for the scenarios, what each one caught, and the results.

## Status

Honest about what has actually been run:

| Area | State |
|---|---|
| Screening flow, validation, storage | Exercised by the eval suite and unit tests |
| Voice (Gemini Live) | Verified end to end against the live API |
| Re-engagement scheduler | Verified end to end — both triggers: an announced absence, and a candidate who simply goes quiet |
| Analytics, traces, guardrails | Covered by unit tests |
| Deployment (Docker / Railway) | Configured, **never deployed** |

Known gaps: no inbound messaging channel ships in this build — the agent is driven through
the web UI, the HTTP API and the voice WebSocket, and a channel adapter would be the next
piece of work; voice and text can't be served by one agent instance at a time; the FAQ is
prompt context rather than real retrieval; the scheduler assumes a single instance.

## Documentation

| Doc | Covers |
|---|---|
| [Process design](docs/phase-1-process-design.md) | Phase 1 — the screening process before any code |
| [Architecture](docs/architecture.md) | Request path, key files, screening flow, output record, design decisions |
| [Capabilities](docs/capabilities.md) | Voice, multi-language, sentiment, traces, analytics |
| [Re-engagement](docs/re-engagement.md) | Scheduled follow-ups: setup, how to try it, troubleshooting |
| [Evaluation](docs/evaluation.md) | Eval harness, scenarios, results, test suite |
| [Deployment](docs/deployment.md) | Container, Railway, production checklist, scaling to 10K/week |
| [ATS integration](docs/ats-integration.md) | Design for handing qualified candidates to an ATS |
| [Requirements coverage](docs/requirements-coverage.md) | Assignment brief mapped to implementation |
