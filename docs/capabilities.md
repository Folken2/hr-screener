# Capabilities

Beyond the core screening flow. Each section says plainly how far the feature has
actually been exercised.

## Multi-language (ES / EN)

Spanish by default; switches to whatever language the candidate writes in, mid-conversation
if they switch, and tags the saved record (`language="en"`). ES/EN are the exercised paths —
eval 04 covers a mid-flow switch. Code-switching is verified in eval
scenario `04-english-switch`.

## Voice interviews (Gemini Live API)

`STREAMING_ENABLED=true` exposes a WebSocket at `/ws/{user_id}/{session_id}` for real-time
spoken conversation. The candidate can interrupt mid-response; transcripts flow both
directions.

Voice needs a **Google AI Studio API key** — the Live API talks to Google directly and does
not go through OpenRouter.

```bash
# .env
STREAMING_ENABLED=true
GOOGLE_API_KEY=your_google_ai_studio_key
```

```bash
STREAMING_ENABLED=true ADK_WEB=true DEV_MODE=true python run_adk.py
```

Open http://localhost:8000/dev-ui/, pick `sazon_screener`, and use the **microphone**
button — the same UI used for text screenings. Audio is PCM 16 kHz in / 24 kHz out.

`static/test_client.html` is a bare WebSocket client against `/ws/{user_id}/{session_id}`,
kept for debugging the raw stream (it prints events and plays the audio queue itself). The
dev UI is the normal way in.

**Speaking works; typing does not.** `STREAMING_ENABLED=true` swaps the root model to a
Gemini Live model, because `LiteLlm` has no `connect()` and `run_live()` raises on an
OpenRouter model. Live models serve `bidiGenerateContent` but not `generateContent` — so the
dev UI's mic works while its text box returns 404, and so does `run_convo_eval.py`. Unset the
flag for text runs; the startup banner prints `STREAMING=True` when it's on. Splitting this into two agent instances
(text on `FAST_MODEL`, live on `LIVE_MODEL`) is the real fix.

Model defaults to `gemini-3.1-flash-live-preview`. Live models rotate through preview → GA →
deprecation quickly; on a model-not-found error, check the current IDs at
https://ai.google.dev/gemini-api/docs/live.

**Choosing a voice.** The Live API picks a default voice. `RunConfig` does have a
`speech_config` field, but ADK's dev UI exposes no picker and this build's
`create_run_config()` (`streaming.py`) doesn't set one. To pin a voice, set `speech_config`
there, or on a `Gemini(...)` model instance instead of a bare model-id string —
`Gemini.connect()` lets the model's config win. Prebuilt voices include Charon, Puck,
Fenrir, Orus, Iapetus, Algieba, Alnilam and Schedar.

## Sentiment guard

Heuristic detection of frustrated, confused, or abusive candidates
(`guardrails/sentiment_guard.py`) — no ML, no extra API call.

It runs on `before_model_callback`, so it sees **every** candidate message rather than only
the turns that happen to call a tool, and writes its reading — `neutral`, `annoyed`,
`confused` or `escalate` — to session state. The
instruction provider reads that state back and appends a tone instruction to the prompt:
re-phrase with concrete options when the candidate is confused, get shorter and more direct
when they are annoyed, offer a human handoff when they escalate. An `escalate` reading is
also logged for follow-up.

## Observability

Every interaction is recorded by `TracePlugin` as structured JSONL — user messages, LLM
requests with latency and token counts, tool calls with duration, errors, lifecycle events.
Files land in `./traces/` automatically; `TRACE_DIR` moves them.

A local dashboard and CLI read those files directly (`nuvel-cli`, pinned in
`requirements.txt`):

```bash
nuvel dashboard                                   # web dashboard, port 8765
nuvel dashboard --port 8765 --source ./traces     # custom port or source
nuvel dashboard --demo                            # bundled demo data

nuvel traces list                # all runs
nuvel traces show <id>           # full event timeline
nuvel traces stats               # aggregate stats per agent
nuvel traces errors --recent 10  # tail recent errors
```

It auto-discovers `./traces/` and `$TRACE_DIR`; pass `--source` for custom paths. The files
are plain JSONL, so nothing depends on that tool being present:

```bash
jq 'select(.event == "llm_error")' traces/*.jsonl # model errors
jq -s 'map(.usage.total_tokens // 0) | add' traces/*.jsonl   # token total
```

Conversation-level rollups (duration, turn counts) are written separately to
`traces/conversations/*.json` by `ConversationTraceWriter`, which is what the analytics
funnel reads.

## Screening analytics

Served by the agent's own FastAPI app — one server to run, deploy and monitor, rather than a
second process on its own port:

| Route | Serves |
|---|---|
| `GET /analytics` | Rendered dashboard — funnel, cities, duration, cost |
| `GET /analytics.json` | Computed metrics as JSON, for scripting or an external dashboard |

Both sit behind the same `API_KEY` middleware as the rest of the surface. For offline use:

```bash
python -m sazon_screener.analytics.report            # text report to stdout
python -m sazon_screener.analytics.report --html     # standalone HTML file
```

Metrics: total / qualified / disqualified, funnel drop-off by stage, average and median
conversation duration, average turns per conversation, city distribution, daily trends,
disqualification reasons, language split, and estimated cost from traces.

Runs that ended before the conversation writer flushed are excluded from the duration
average rather than counted as zero, which would drag it down invisibly.
