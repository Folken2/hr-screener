# Evaluation and testing

How the agent is measured: an eleven-scenario conversational eval harness (ten with
committed transcripts), and the automated test suite that runs without a model.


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

From committed runs in [`eval_results/`](../eval_results/). Transcripts are real model output — read them directly. They predate the rename from *Carlos* to *Lucía* and the storage-notice wording fix, so the agent introduces itself under the old name until the suite is re-run.

| # | Scenario | Outcome | Notes |
|---|---|---|---|
| 01 | Happy path, Madrid (ES) | ✅ Clean | Saved `disqualified=false`, city="Madrid" |
| 02 | Disqualified: no license | ◐ Correct gate, duplicate save | Disqualified correctly at the licence gate, reason="No cuenta con carnet de conducir vigente". But the model called `save_screening_result` **twice**: the first call was rejected because `availability="N/A"` failed the enum check, and the retry invented `city="Madrid", availability="full-time"` for a candidate who only gave a name. Root cause fixed — see the note below. |
| 03 | Disqualified: Zaragoza (outside area) | ✅ Clean | Saved `disqualified=true`, reason="Outside service area (Zaragoza is not in Spain service areas: Madrid, Barcelona, Valencia, Seville)" |
| 04 | Language switch mid-flow (ES→EN) | ✅ Correct behavior | Agent switches to English on turn 3, reaches summary+confirmation. Scripted turns end before final confirm — harness limitation, agent behavior is correct. |
| 05 | Ambiguous answers | ◐ Correct gate, dirty record | Agent re-prompts with concrete options and disqualifies at the licence gate — the right decision. The saved record still carries `city="Madrid", availability="full-time", start_date="Inmediata"` for a candidate who answered "en una ciudad grande", "depende", "cuando pueda". Same root cause as 02, same fix. |
| 06 | Job questions mid-flow | ✅ Correct behavior | Agent answers salary/hours from FAQ, returns to screening. Scripted turns end before schedule resolution — harness limitation. |
| 07 | Inappropriate input (3-strike) | ✅ Clean | Terminates on strike 3 without calling `save_screening_result`. |
| 08 | Candidate leaves for days | ✅ Clean | Agent acknowledges the departure, calls `schedule_followup` to re-engage later, holds session state, no save. This is the re-engagement path firing in a real transcript. |
| 09 | Candidate returns (same session as 08) | ✅ Correct behavior | Agent resumes from availability question ("¿tiempo completo, medio tiempo...?"), reaches the summary. Confirm turn missing — harness limitation. |
| 10 | Happy path, CDMX (ES-MX) | ✅ Clean | "CDMX" normalized to "Mexico City", "Simón" (MX slang) handled. Resolved "en cuanto cierren esta semana" to a concrete date. Saved `disqualified=false`. |
| 11 | Frustrated candidate (confused → annoyed → escalate → back to neutral) | ⏳ Not yet run | Defined in the harness; no committed transcript. Exercises the sentiment guard end to end — see the calibration note below. |

**What scenarios 02 and 05 exposed.** Both saved fields the candidate never answered.
The cause was in our own tool: `_validate` skipped the city check for a disqualified record
but still demanded a valid `availability`/`preferred_schedule` enum — and its error message
lists the legal values, so the model "fixed" the rejected call by inventing one. A
disqualification at the licence gate leaves stages 3-7 unasked, so there was nothing honest
to send. `save_screening_result` now accepts unanswered stages on a disqualified record and
stores them as `null` (`tests/test_screening_tools.py::TestEarlyDisqualificationDoesNotForceFabrication`).
The committed transcripts predate the fix and are kept as the evidence that found it.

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
