# Architecture

How the agent is put together: the request path, the files that matter, the
screening flow it runs, and the record it writes.


```
  Candidate (ADK web UI / HTTP / voice WebSocket)
                │
                ▼
  FastAPI  ──  run_adk.py
  · API-key middleware      · /health, /debug-info
  · request-ID tracing      · /analytics dashboard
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

## Key files

| File | Role |
|---|---|
| `sazon_screener/agent.py` | `LlmAgent` — model, instruction provider, tool list, guardrail callbacks. `LazySkillToolset` re-reads `SKILL.md` on mtime change (no restart). |
| `sazon_screener/prompt/instructions.py` | Identity prompt — persona name (`PERSONA_NAME`), tone, messaging style, language-switch rule, plus the per-turn date/time and sentiment blocks. Screening flow lives in `SKILL.md`. |
| `sazon_screener/skills/sazon-screener-flow/SKILL.md` | The screening SOP — 7 stages, validation, gates, edge cases, FAQ, output schema. |
| `sazon_screener/tools/save_screening.py` | `FunctionTool`. Typed signature → ADK derives the schema the model must fill. Writes one timestamped JSON file per screening. |
| `sazon_screener/config/llm.py` | `FAST_MODEL` as a `LiteLlm` instance pointed at OpenRouter, plus `LIVE_MODEL` (a bare Gemini model id used for voice, which talks to Google directly) and retry/timeout config. |
| `run_adk.py` | FastAPI entrypoint. Mounts the ADK app, API-key auth, health checks, analytics and the cron routes. |

## Screening flow

Seven data-collection stages, two hard gates:

| # | Stage | Field | Validation | Gate |
|---|---|---|---|---|
| 1 | Saludo (`greeting`) | `full_name` | Non-empty; a single word is accepted after 3 attempts | — |
| 2 | Licencia | `has_drivers_license` | Yes/No — *No* ends the interview | **Yes** |
| 3 | Ciudad | `city` | Must match the service-area list (aliases accepted: Sevilla, CDMX, DF, Ciudad de México); stored as the candidate gave it. Only enforced when not already disqualified | **Yes** |
| 4 | Disponibilidad | `availability` | `full-time` / `part-time` / `weekends` | — |
| 5 | Horario | `preferred_schedule` | `morning` / `afternoon` / `evening` / `flexible` | — |
| 6 | Experiencia | `delivery_experience_years`, `delivery_platform` | Years as float, nullable (`0.5` = 6 months, `null` = asked but unanswered); negatives rejected; platform nullable | — |
| 7 | Fecha inicio | `start_date` | Free text | — |

Wrapped by greeting at the start and summary+confirmation at the end. Both gates still call `save_screening_result` with `disqualified=True` and a reason.

Full rationale for stage ordering, branching, and edge-case handling is in [`docs/phase-1-process-design.md`](phase-1-process-design.md).

## Output record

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
| **Full conversation** — every turn, LLM request/response, tool call, latency, token counts | `traces/conversations/<date>_<session>.json` | `ConversationTraceWriter` via `TracePlugin` |

`save_screening_result` also returns a **post-conversation summary** — status (APTO / DESCALIFICADO), city, availability, schedule, experience, start date, and disqualification reason where applicable — which the agent shows the candidate for confirmation before the record is written.

## Prompt vs skill separation

`prompt/instructions.py`: identity, tone, messaging style, language-switch rule. No screening flow details.

`skills/sazon-screener-flow/SKILL.md`: the entire SOP — 7 stages, validation rules, gates, edge cases table, FAQ table, output schema. This is the single source of truth for how the interview runs.

**Why separate:** the skill is hot-reloaded on mtime change (no restart needed to tweak a gate or FAQ entry). The prompt stays small — identity and tone rarely change, and keeping them out of the skill avoids accidental edits to the agent's personality when adjusting screening logic.

The skill directory name (`sazon-screener-flow`) must match the `name` field in SKILL.md's YAML frontmatter — an ADK `SkillToolset` requirement. If they differ by one character, the agent won't load the skill.

---

## Design decisions

**Why Google ADK?** The screening problem is stateful multi-turn conversation producing a structured artifact — ADK's shape. Session state across turns is handled by the framework. `FunctionTool` derives its schema from the Python signature, so `save_screening_result`'s typed parameters *are* the output contract. Plugin/callback lifecycle means cost tracking, tracing, and guardrails live outside agent code. Rolling this by hand means rebuilding all three.

**Why `openrouter/google/gemini-3.7-flash`?** Spanish quality first — this agent is Spanish-first with English code-switching, and Gemini handles both natively. Cost: at $0.75/M input and $3.75/M output, a completed screening runs about half a cent, so 200/week is a couple of dollars. Latency: a candidate mid-chat expects a reply in seconds, not tens of seconds. Behind OpenRouter, swapping models is an env-var edit.

**Why JSON files for screening records?** The right amount of infrastructure for a screening demo is none. Files are `cat`-able, `jq`-able, diffable, and they make the output contract visible. Deliberately the wrong choice at scale: 200/week is ~10k records/year, at which point Postgres or a direct ATS push becomes appropriate. `save_screening_result` is the swap boundary — change the implementation, nothing else changes.

**Why a skill file instead of a longer prompt?** Screening logic changes far more often than agent personality, and it changes at a different altitude — a recruiter should be able to add an FAQ row or a service city without touching Python. Hot-reload makes that a file edit, not a deploy.

---

## Plugin chain

Sixteen plugins mount through ADK's lifecycle, in this order (`plugins/__init__.py`):

`memory` · `session_activity` · `cost_guard` · `context_window` · `trace` · `context_filter` ·
`console_logger` · `tool_events` · `resilience` · `guardrails` · `cron_isolation` · `cache` ·
`self_healing` · `save_files_as_artifacts` · `adk_recordings` · `adk_replay`

`session_activity` stamps each session's last turn so the cron tick can find candidates who
went quiet — see [Re-engagement](re-engagement.md).

The `guardrails` plugin holds the **halt** guards — no-progress and repeated-failure. The
other three guardrails are agent callbacks rather than plugins: `sentiment_callback` on
`before_model_callback`, `exfil_guard` and `command_guard_callback` on `before_tool_callback`
(`agent.py`). The distinction matters when tracing a block: a plugin sees every run, a
callback only the hook it is bound to.

---

## Project layout

```
sazon-screener/
├── docs/phase-1-process-design.md   # Phase 1 deliverable — process design
├── docs/ats-integration.md          # ATS integration spec (design only)
├── run_adk.py                       # FastAPI entrypoint — auth, health, analytics, cron
├── run_convo_eval.py                # 11-scenario conversation eval harness
├── eval_results/                    # Committed eval transcripts (10 JSON files)
├── Dockerfile · railway.json        # Container build + Railway deploy config
├── .env.example                     # OPENROUTER_API_KEY, DEV_MODE, SAZON_CRON_*, …
├── AGENTS.md · CLAUDE.md            # Coding-agent guidance (Claude Code, Cursor)
│
├── sazon_screener/
│   ├── agent.py                     # LlmAgent + LazySkillToolset + guardrail/sentiment callbacks
│   ├── prompt/instructions.py       # Identity, tone, language rules
│   ├── skills/sazon-screener-flow/SKILL.md  # Screening SOP: stages, gates, FAQ, output schema
│   ├── tools/save_screening.py      # FunctionTool → data/screenings/*.json
│   ├── tools/mark_stage.py          # Track completed screening stages
│   ├── tools/schedule_followup.py   # Schedule re-engagement jobs
│   ├── config/llm.py                # LiteLlm → OpenRouter → gemini-3.7-flash
│   ├── invocation.py                # session bootstrap + single-turn agent run (cron)
│   ├── activity.py                  # open screenings + when each candidate last spoke
│   ├── harness.py                   # single wiring point: services, plugins, Runners
│   ├── plugins/                     # Cost guard, trace, context window, cache, resilience, …
│   ├── guardrails/                  # exfil, command, sentiment, no-progress, repeated-failure
│   ├── analytics/                   # Metrics, renderers, and the /analytics routes
│   ├── state/                       # Markdown long-term memory, session state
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
