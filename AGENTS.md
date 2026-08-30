# Sazón Screener — AGENTS.md

Guidance for AI coding agents working in this repository.

## Overview

ADK-based agent that screens delivery-driver candidates for Grupo Sazón (45 locations, Spain/Mexico). Stateful multi-turn conversation → structured JSON output.

## Project structure

```
sazon-screener/
├── run_adk.py                    # FastAPI entrypoint: auth, health, analytics, cron
├── run_convo_eval.py             # 11-scenario conversation eval harness (real LLM)
├── Dockerfile                    # Railway deployment
├── railway.json                  # Railway config (health at /health, docker build)
├── .env.example                  # OPENROUTER_API_KEY, DEV_MODE, SAZON_CRON_*, …
├── requirements.txt              # google-adk, litellm, fastapi, sqlalchemy, nuvel-cli (traces)
│
├── sazon_screener/
│   ├── agent.py                  # LlmAgent + LazySkillToolset + guardrail callbacks
│   ├── prompt/instructions.py    # Identity (PERSONA_NAME) — tone, language rules, time + sentiment blocks
│   ├── tools/                    # save_screening, mark_stage, schedule_followup, memory, halt
│   ├── skills/sazon-screener-flow/SKILL.md  # Screening SOP
│   ├── config/llm.py             # LiteLlm → OpenRouter models
│   ├── config/paths.py           # Path resolution helpers
│   ├── config/seed.py            # Copies in-repo seeds into a deployment volume
│   ├── invocation.py             # Session bootstrap + single-turn agent run (cron)
│   ├── activity.py               # Open screenings + last-activity (inactivity sweep)
│   ├── harness.py                # Single wiring point: services, plugins, Runners
│   ├── analytics/                # Funnel, duration, cost; /analytics routes
│   ├── plugins/                  # CostGuard, TracePlugin, ContextWindow, Cache, resilience
│   ├── guardrails/               # exfil_guard, command_guard, command_safety
│   ├── state/memory.py           # Markdown long-term memory (save/recall/update)
│   ├── cron/                     # Cron scheduler, delivery, isolation, routes
│   ├── streaming.py              # Gemini Live API (WebSocket voice)
│
├── tests/test_agent.py           # Record/replay golden conversation tests
├── eval_results/                 # Committed eval transcripts (all 11 scenarios)
├── memory/                       # Root-level memory files (AGENT_MEMORY.md, etc.)
└── static/test_client.html       # Voice test client (mic → WebSocket)
```

## How to run

```bash
# Setup (uv preferred)
uv venv
source .venv/bin/activate
uv pip install -r requirements.txt
cp .env.example .env  # add OPENROUTER_API_KEY

# Start the agent server
DEV_MODE=true python run_adk.py

# Same server, plus ADK's web UI at /dev-ui/
ADK_WEB=true DEV_MODE=true python run_adk.py

# Trace dashboard (separate terminal)
nuvel dashboard
```

## Key architecture decisions

- **ADK owns conversation state** — session, tool dispatch, plugin lifecycle
- **LiteLLM** is the model-adapter layer; swap models via env var
- **OpenRouter** is the gateway — one key, any model
- **Prompt vs Skill separation** — identity lives in `instructions.py`, screening flow in `SKILL.md`. Skills hot-reload on mtime change.
- **Skill directory name MUST match SKILL.md frontmatter `name`** — ADK SkillToolset requirement. Off by one char → silent no-load.
- **JSON files for output** — right amount for demo scale. `save_screening_result` is the swap boundary.
- **TracePlugin** writes JSONL to `./traces/` — browsable via `nuvel dashboard` or `nuvel traces`, or with `jq`.

## Common commands

```bash
# Run all 10 eval scenarios
.venv/bin/python run_convo_eval.py

# Single scenario
.venv/bin/python run_convo_eval.py 03-dq

# Replay tests (no LLM cost)
python -m pytest tests/ -v

# Record golden conversation (requires OPENROUTER_API_KEY)
RECORD=true python -m pytest tests/test_agent.py -v -k test_golden_greeting

# Diagnose install
nuvel doctor

# Trace dashboard
nuvel dashboard
nuvel traces list

# Screening analytics (text or HTML)
python -m sazon_screener.analytics.report
python -m sazon_screener.analytics.report --html --output report.html
```

## Conventions

- Python 3.11+
- No external DB dependency in DEV_MODE (in-memory sessions)
- `data/screenings/` and `traces/` gitignored
- Model pin: `openrouter/google/gemini-3.7-flash` default, override via `FAST_MODEL` (text) or `LIVE_MODEL` (voice)
- Spanish default, English code-switch, tags `language` field in output