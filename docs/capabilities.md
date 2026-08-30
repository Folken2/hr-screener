# Capabilities

Beyond the core screening flow. Each section says plainly how far the feature has
actually been exercised.

## Multi-language (ES / EN)

Spanish by default; switches to English if the candidate writes in English, mid-conversation
if they switch, and tags the saved record `language="en"`. Code-switching is verified in eval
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
STREAMING_ENABLED=true DEV_MODE=true python run_adk.py
```

Then open http://localhost:8000/static/test_client.html in Chrome and allow mic access.
Audio is PCM 16 kHz in / 24 kHz out, handled by the bundled test client.

**Voice and text are mutually exclusive.** `STREAMING_ENABLED=true` swaps the root model to a
Gemini Live model, because `LiteLlm` has no `connect()` and `run_live()` raises on an
OpenRouter model. Live models don't serve `generateContent`, so while the flag is set, text
chat — Telegram, the web UI, and `run_convo_eval.py` — returns 404. Unset it for text runs;
the server logs a warning at startup when it's on. Splitting this into two agent instances
(text on `FAST_MODEL`, live on `LIVE_MODEL`) is the real fix.

Model defaults to `gemini-3.1-flash-live-preview`. Live models rotate through preview → GA →
deprecation quickly; on a model-not-found error, check the current IDs at
https://ai.google.dev/gemini-api/docs/live.

**Choosing a voice.** The Live API picks a default voice, and neither ADK's dev UI nor its
live `RunConfig` exposes a picker. To pin one, pass a `speech_config` on the *model* — a
`Gemini(...)` instance rather than a bare model string — since `Gemini.connect()` lets the
model's `speech_config` override the run config's. Prebuilt voices include Charon, Puck,
Fenrir, Orus, Iapetus, Algieba, Alnilam and Schedar.

## Sentiment guard

Heuristic detection of frustrated, confused, or abusive candidates
(`guardrails/sentiment_guard.py`) — no ML, no extra API call.

It runs on `before_model_callback`, so it sees **every** candidate message rather than only
the turns that happen to call a tool, and writes its reading to session state. The
instruction provider reads that state back and appends a tone instruction to the prompt:
re-phrase with concrete options when the candidate is confused, get shorter and more direct
when they are annoyed, offer a human handoff when they escalate. An `escalate` reading is
also logged for follow-up.

## Telegram gateway

> **Status: implemented, never exercised end-to-end.** The webhook route, secret
> verification, attachment handling, group-mention gating and typing indicator are all
> written, and the constant-time secret comparison is unit-tested — but no message has ever
> travelled through a real bot. There is no test that issues a request to the webhook.
> Treat it as a designed integration, not a proven one.

Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` in `.env`, expose the host over
HTTPS, and point your bot's webhook at `/gateways/telegram`. The `X-Telegram-Bot-Api-Secret-Token`
header is verified on every request; `/gateways/*` is exempt from the API-key middleware
because Telegram cannot send our key.

What it handles: text and captions, photo/document attachments in both directions (with size
and count caps), DM vs group scoping — in groups the bot only answers on an @-mention, a
`/command`, or a reply to itself — a typing indicator refreshed every 4s while the agent
thinks, and slash commands intercepted before the agent runs.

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
jq 'select(.event == "error")' traces/*.jsonl     # recent errors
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
