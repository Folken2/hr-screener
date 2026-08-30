# Requirements coverage

How this repo maps to the assignment brief ([`assigment.md`](assigment.md)).

## Deliverables

| Deliverable | Status | Where |
|---|---|---|
| Git repository with source code | ✅ | This repo |
| Process design document (Phase 1) | ✅ | [`phase-1-process-design.md`](phase-1-process-design.md) |
| README — setup, architecture, design decisions, improvements | ✅ | [`../README.md`](../README.md) and this `docs/` folder |
| Sample conversations | ✅ | [`../eval_results/`](../eval_results/) — 10 verbatim transcripts |
| Demo video (5–10 min) | ⏳ | Link to be added before the presentation |

## Core requirements (Phase 2)

| Requirement | Implementation |
|---|---|
| Language: Python | Python 3.11+; ADK agent package under `sazon_screener/` |
| LLM: your choice, justified | `openrouter/google/gemini-3.7-flash` — [rationale](architecture.md#design-decisions) |
| Natural dialogue following the Phase 1 design | `SKILL.md` encodes the Phase 1 flow as the agent's SOP; hot-reloaded |
| Structured JSON output, all screening fields | `save_screening_result` typed signature → [output record](architecture.md#output-record) |
| Validation, graceful re-ask on invalid input | Two layers: per-stage conversational rules in the skill, and enforcement in `save_screening_result`, which rejects an out-of-area city, an unknown availability/schedule, an empty name or negative experience and returns the allowed values so the agent re-asks instead of persisting a bad record. Eval 05 exercises ambiguous answers |
| Full conversation history | ADK session state; evals 08→09 resume the same session across a multi-day gap |
| Storage: conversations **and** extracted data | Conversations → `traces/conversations/*.json`; screenings → `data/screenings/*.json` |
| Post-conversation summary | The agent presents a summary for confirmation before saving; `save_screening_result` returns it formatted (name, status, city, availability, schedule, experience, start date, DQ reason) |
| Error handling, no crashes on unexpected input | 3 LiteLLM retries + 120s timeout; guardrail callbacks (exfiltration, command injection, no-progress, repeated-failure); 3-strike termination on inappropriate input (eval 07) |

## Bonus features

| Feature | Status | Notes |
|---|---|---|
| Voice agent | ✅ | Gemini Live API over WebSocket, barge-in supported — [details](capabilities.md#voice-interviews-gemini-live-api). Mutually exclusive with text chat |
| Multi-language ES/EN | ✅ | Detects and switches mid-conversation, tags the record. Code-switching verified in eval 04 |
| Sentiment analysis | ✅ | Heuristic frustration/confusion/escalation detection on every candidate message, fed back into the prompt as a tone instruction |
| Analytics | ✅ | Completion funnel, drop-off by stage, duration, city split, DQ reasons, daily trends, cost — served at `/analytics` |
| Re-engagement | ✅ | Two triggers: `schedule_followup` for an announced absence (evals 08→09), and an inactivity sweep for a candidate who simply stops replying — both resume the candidate's own conversation. [Details](re-engagement.md) |
| Guardrails | ✅ | **Code:** exfiltration scan on tool arguments, no-progress halt, repeated-failure halt. A command-injection guard is wired but inert — this agent has no shell tool. **Prompt-enforced:** off-script redirection and 3-strike termination (eval 07) |
| Tests | ✅ | 19 eval scenarios (11 cooperative, 8 adversarial), all with committed transcripts + 182 automated tests, no LLM calls |
| Deployment | ◐ | Container + Railway config shipped, **never deployed** — [status](deployment.md) |
| RAG over an FAQ base | ✖ | Not implemented as retrieval. Job FAQs are answered from a table inside `SKILL.md` — correct at this corpus size, but that is prompt context, not RAG |
| ATS integration design | ✅ | Design only, no code — outbox delivery, field mapping, idempotency, retry/DLQ, GDPR + LFPDPPP handling: [`ats-integration.md`](ats-integration.md) |
