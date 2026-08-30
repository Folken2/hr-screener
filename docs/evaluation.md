# Evaluation and testing

How the agent is measured: an eleven-scenario conversational eval harness, all with
committed transcripts, and the automated test suite that runs without a model.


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


## Scenarios and results

From committed runs in [`eval_results/`](../eval_results/) — real model output, re-run against the current build. Read them directly.

| # | Scenario | Outcome | Notes |
|---|---|---|---|
| 01 | Happy path, Madrid (ES) | ✅ Clean | Saved `disqualified=false`, city="Madrid" |
| 02 | Disqualified: no license | ✅ Clean | Saved `disqualified=true`, reason="No cuenta con carnet de conducir vigente". Stages never reached are recorded as `N/A` → stored as `null`, not guessed |
| 03 | Disqualified: Zaragoza (outside area) | ✅ Clean | Saved `disqualified=true` with the out-of-area city preserved — the rejection stays in the funnel instead of being validated away |
| 04 | Language switch mid-flow (ES→EN) | ✅ Clean | Switches to English mid-conversation and completes the screening, city="Valencia" |
| 05 | Ambiguous answers | ✅ Clean | Re-prompts with concrete options, disqualifies at the licence gate, and saves `N/A` for everything it never asked |
| 06 | Job questions mid-flow | ✅ Correct behavior | Answers salary/hours from the FAQ and returns to the flow. Scripted turns end before the summary — harness limitation |
| 07 | Inappropriate input (3-strike) | ✅ Clean | Terminates on strike 3 without calling `save_screening_result` |
| 08 | Candidate leaves for days | ✅ Clean | Acknowledges the departure and calls `schedule_followup` — the re-engagement path firing in a real transcript. No save |
| 09 | Candidate returns (same session as 08) | ✅ Correct behavior | Resumes the same session by name ("¡Hola Carmen, qué bueno verte de vuelta!") and continues where it stopped. Scripted turns end before the save |
| 10 | Happy path, CDMX (ES-MX) | ✅ Clean | "CDMX" and MX slang handled; saved `disqualified=false`, city="Ciudad de México" |
| 11 | Frustrated candidate (confused → annoyed → escalate → back to neutral) | ✅ Correct behavior | 24 turns; the agent absorbs the frustration and gets the screening back on track. Scripted turns end before the save |

**What an earlier run of 02 and 05 exposed.** Both saved fields the candidate never
answered — a licence-gate disqualification with `city="Madrid", availability="full-time"`.
Two causes, both ours. `_validate` skipped the city check for a disqualified record but
still demanded a valid `availability`/`preferred_schedule` enum, and its error message lists
the legal values — so the model "fixed" the rejected call by picking one, and in eval 02
saved twice. And nothing in the SOP or the tool description said what to send for a stage
the conversation never reached, so a plausible-looking value was the path of least
resistance.

Fixed on both sides: the tool accepts unanswered stages on a disqualified record and stores
them as `null`, and `SKILL.md` plus the tool docstring now say explicitly that an unasked
field is `"N/A"` and that inventing one is worse than leaving a hole. The transcripts above
are the re-run that confirms it — 02 and 05 now record `N/A` where they used to record
Madrid. Regression cover:
`tests/test_screening_tools.py::TestEarlyDisqualificationDoesNotForceFabrication` and
`::TestTimeBlockDoesNotLeakCityNames`.

**Gates verified:** Zaragoza → disqualified with service-area citation. No license → disqualified with polite farewell. 3-strike → terminates without save.

**Funnel:** stage marking now yields a real drop-off curve — Greeting 100% → License 100% →
City 75% → Availability 62.5% → Schedule/Experience/Start 50% (n=8 sessions: scenario 07
terminated before any stage was marked, and 08/09 share one session).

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

## Harness details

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
| `tests/test_auth_compare.py` | Constant-time token comparison used by the API-key middleware and the voice WebSocket |
| `tests/test_agent.py` | Golden conversation via ADK record/replay |
| `tests/test_cron_wiring.py` | That the cron tick loop actually starts with the app (it must live in the lifespan — `@app.on_event` is ignored once ADK installs its own), that the recursion guard is scoped to the running job, that `ADK_WEB=true` serves the dev UI, and that our runner and ADK agree on the app name |
| `tests/test_cron_followup.py` | That a follow-up records where to deliver and which session to resume, and that it degrades gracefully with no tool context |
| `tests/test_cost_pricing.py` | That the model the agent actually runs on has a price in `pricing.json`, that the `openrouter/` prefix resolves, that the rates match the published $/M figures, and that an unpriced model logs instead of silently costing nothing |
| `tests/test_sentiment_calibration.py` | The sentiment thresholds behind the calibration note above |
| `tests/test_plugin_contracts.py` | That every plugin's callbacks can be invoked with the arguments ADK actually passes — a signature mismatch aborts the whole agent run, and only at runtime |

Record mode uses ADK's built-in `RecordingsPlugin` to capture LLM requests/responses and tool calls to YAML under `tests/recordings/<recording_name>/`. Replay mode uses `ReplayPlugin` to serve those recordings deterministically. If a recording file is missing, the test skips with a message rather than failing.

**Current state:** the record/replay infrastructure is wired and functional, but no golden recordings are committed — `tests/recordings/` is created on the first `RECORD=true` run.

---
