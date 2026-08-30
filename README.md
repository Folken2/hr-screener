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
trace. Ten verbatim transcripts — including the disqualification, code-switching and
re-engagement paths — are in [`eval_results/`](eval_results/); they predate a rename, so the
agent introduces itself there as *Carlos* rather than *Lucía*.

## Quickstart

Python 3.11+ and an OpenRouter API key.

```bash
uv venv && source .venv/bin/activate      # or: python3 -m venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt        # or: pip install -r requirements.txt

cp .env.example .env                      # add OPENROUTER_API_KEY

ADK_WEB=true DEV_MODE=true python run_adk.py
```

Open **http://localhost:8000/dev-ui/** and pick `sazon_screener`.

`DEV_MODE=true` keeps sessions in memory, so no database is needed. Dropping `ADK_WEB=true`
runs the API alone: `GET /health` (public), `POST /run_sse` (streaming), `GET /analytics`.

> `adk web .` shows the same UI but is a separate ADK entrypoint — it doesn't load this
> project's `run_adk.py`, so it runs neither the scheduler nor the plugin chain. Prefer
> `ADK_WEB=true python run_adk.py`.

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

```bash
python -m pytest tests/ -q          # 152 tests, no LLM calls, no cost
python run_convo_eval.py            # 11 conversation scenarios against the live model
python run_convo_eval.py 03-dq      # one scenario
```

→ [Evaluation](docs/evaluation.md) for the scenarios, scoring and results.

## Status

Honest about what has actually been run:

| Area | State |
|---|---|
| Screening flow, validation, storage | Exercised by the eval suite and unit tests |
| Voice (Gemini Live) | Verified end to end against the live API |
| Re-engagement scheduler | Verified end to end — a job fires and resumes the candidate's conversation |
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
