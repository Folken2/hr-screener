# Sazón Screener — CLAUDE.md

## Quick start

```bash
uv venv && source .venv/bin/activate && uv pip install -r requirements.txt
# no uv? python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
cp .env.example .env  # add OPENROUTER_API_KEY — every feature is on from here
DEV_MODE=true python run_adk.py             # agent on :8000
ADK_WEB=true DEV_MODE=true python run_adk.py  # + ADK web UI at :8000/dev-ui/
nuvel dashboard                             # trace dashboard on :8765
```

## Project rules

- **Don't touch `data/screenings/` or `traces/`** — they're gitignored runtime output
- **Don't edit the skill directory name** unless you also fix the `name` frontmatter in `SKILL.md` — they must match or the skill silently won't load
- **Prompt vs Skill**: `instructions.py` = identity/tone, `SKILL.md` = screening flow logic. Edits to the screening flow go in the skill, not the prompt
- **Python 3.11+**, no external DB in DEV_MODE
- **Model**: `openrouter/google/gemini-3.7-flash`. Override via `FAST_MODEL` env var
- **`tests/test_agent.py` uses record/replay**: `RECORD=true` captures a golden; none is committed, so it skips until you record one. The other test files are plain unit tests

## Key gotchas

- **ADK SkillToolset bug**: skill dir name must exactly match `name` in `SKILL.md` frontmatter or the toolset is silently skipped every turn
- **No response caching**: every turn is a fresh model call. `CachePlugin` caches *tool* results only, and its `CACHEABLE_TOOLS` set is currently empty
- **`nuvel doctor`** before debugging mysterious import/routing issues
- **Voice requires `GOOGLE_API_KEY`** (not OpenRouter) — Gemini Live API talks to Google directly
- **Cron needs `run_adk.py`**: the tick loop starts from its FastAPI lifespan, so `adk web` stores jobs but never fires them. Startup hooks must go in the lifespan — ADK installs its own, which makes `@app.on_event` a silent no-op
- **A follow-up run is not candidate activity**: it goes through the same runner, so `after_run_callback` fires for it. `SessionActivityPlugin` skips while the cron isolation marker is set — without that, the agent's own nudge resets the attempts budget and it nudges forever
- **Follow-ups need a shared session store**: without `SESSION_SERVICE_URI`, the UI and the runner build separate in-memory stores and a follow-up resumes an empty conversation. `.env.example` sets it to `sqlite+aiosqlite:///./.adk/sessions.db`, so this only bites when running with a hand-rolled env
- **Cron and inactivity are live in `.env.example`** (`SAZON_CRON_ENABLED=1`, `SAZON_INACTIVITY_ENABLED=1`) but still *off* in code when unset — so tests, one-off `python -c` runs and production (which reads platform env) get the off default. Don't assume either is running just because the file says so

## Test / Eval

```bash
python -m pytest tests/ -v                      # replay mode (free)
.venv/bin/python run_convo_eval.py 03-dq         # single eval scenario
.venv/bin/python run_convo_eval.py               # all 11 scenarios
nuvel traces errors --recent 10                  # recent errors from last run
```

## File map

| File | Purpose |
|------|---------|
| `run_adk.py` | FastAPI entrypoint — auth, health, routes |
| `sazon_screener/agent.py` | LlmAgent definition + plugin chain |
| `sazon_screener/prompt/instructions.py` | Identity, tone, language rules |
| `sazon_screener/skills/sazon-screener-flow/SKILL.md` | Screening SOP |
| `sazon_screener/tools/save_screening.py` | Output writer (JSON) |
| `sazon_screener/config/llm.py` | LiteLlm config, model names, retries |
| `sazon_screener/plugins/trace_plugin.py` | JSONL trace writer |
| `sazon_screener/streaming.py` | Voice (Gemini Live API) |
| `run_convo_eval.py` | 11-scenario eval harness |
| `tests/test_agent.py` | Record/replay tests |