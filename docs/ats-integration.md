# ATS Integration — Design

**Status:** design only, not implemented. No code in this repo calls an ATS.

Today a completed screening becomes a JSON file on disk and a recruiter reads it. That is
the right amount of infrastructure for ~200 applications/week and a demo, and the wrong
amount for a real deployment: recruiters already live in an ATS, and asking them to leave
it is how a screening tool stops being used. This document specifies the integration
without building it.

---

## 1. Where it attaches

`save_screening_result` is the seam. It is the only place a completed screening becomes
durable, it already owns the field contract, and the agent depends on nothing but its
return value.

```
  agent → save_screening_result(...)
              │
              ├─→ data/screenings/*.json     (keep — cheap local audit trail)
              └─→ outbox row → ATS worker → POST /candidates
```

The tool signature does not change. The agent does not learn what an ATS is — it keeps
calling one typed function and receiving a summary string. Everything below happens behind
that call.

**Why an outbox rather than a direct HTTP call inside the tool:** a candidate is mid-conversation
waiting for a reply. An ATS timeout must never become agent latency, and an ATS
outage must never lose a screening the candidate already completed. The tool writes a row
and returns; a worker drains it. This is the standard transactional-outbox pattern, and it
is what makes delivery retryable and observable.

---

## 2. Field mapping

The screening record maps onto a generic ATS candidate + application pair. Names below use
Greenhouse's Harvest API vocabulary as the reference shape; Workable, Recruitee, and
Teamtailor differ in naming, not in structure.

| Screening field | ATS target | Transform |
|---|---|---|
| `full_name` | `first_name`, `last_name` | Split on last whitespace; Spanish and Mexican candidates commonly carry two surnames, so **everything after the first token becomes `last_name`** rather than assuming two parts |
| `city` | `custom_fields.city` + `office_id` | Already normalized to a canonical service area by the agent; map to the office serving that city |
| `has_drivers_license` | `custom_fields.drivers_license` (boolean) | Direct |
| `availability` | `custom_fields.availability` (enum) | Direct — the agent constrains it to `full-time` / `part-time` / `weekends` |
| `preferred_schedule` | `custom_fields.shift` (enum) | Direct |
| `delivery_experience_years` | `custom_fields.experience_years` (decimal) | Direct; `null` means "asked, not answered", which is not the same as `0` and must not be coerced |
| `delivery_platform` | `custom_fields.prior_platform` | Nullable free text |
| `start_date` | `custom_fields.start_date_raw` | **Free text, deliberately.** "el próximo lunes" is not a date. Parsing it server-side without the conversation's timezone and send time invents precision. Store the raw string; parse in a later pass that has the conversation timestamp, and write to a typed `start_date` only when parsing is unambiguous |
| `language` | `custom_fields.preferred_language` | Drives the language of every later recruiter touchpoint |
| `disqualified` | application `status` | `false` → `active`; `true` → `rejected` |
| `disqualification_reason` | `rejection_reason` | Mapped to the ATS's reason enum, not sent as free text — see §3 |
| `screened_at` | `applied_at` | ISO 8601, UTC |
| — | `source` | Constant: `sazon-screener-agent`, so recruiter-sourced and agent-sourced candidates stay separable in reporting |

### Disqualified candidates are still pushed

Sending only qualified candidates would be cheaper and is wrong. The rejected records are
what prove the funnel: without them nobody can answer "how many applicants did we lose at
the license gate, and should we be recruiting in Zaragoza after all?" They go in with
`status=rejected` and a reason, and the ATS becomes the single source of truth for the
funnel rather than a second dashboard.

---

## 3. Rejection reasons must be an enum

The agent currently writes a human sentence (`"No cuenta con licencia"`,
`"Outside service area (Zaragoza)"`). That is right for a `summary` and wrong for a field
anyone will group by — free text does not aggregate, and it silently changes wording
whenever the prompt is edited.

Add a typed `disqualification_code` to `save_screening_result` alongside the human reason:

| Code | Meaning |
|---|---|
| `no_drivers_license` | Failed the license gate |
| `outside_service_area` | City is not a service area |
| `inappropriate_conduct` | Terminated by the 3-strike guardrail |
| `abandoned` | Never completed; closed by re-engagement timeout |

The prose reason still ships, for the recruiter reading one record. The code is what the
ATS filters and reports on. This is the one change to the tool signature the integration
actually requires.

---

## 4. Delivery contract

```http
POST /v1/candidates
Authorization: Bearer <token from secret manager>
Idempotency-Key: <screening_id>
Content-Type: application/json
```

**Idempotency.** The record carries no id today — the only identifier is its filename
(timestamp + slugified name), which is *not* a safe key: eval 02 produced two files for the
same candidate seconds apart. Step one of this integration is giving the record an explicit
id (session id + `screened_at`) and keying on that. Retries are guaranteed by the design, so the endpoint must be safe to call twice —
if the ATS has no idempotency support, the worker looks up by `source_id` before creating,
and the local outbox row is only marked `sent` after a confirmed 2xx. Duplicate candidates
in an ATS are expensive to clean up manually; this is the part not to get clever with.

**Retries.** Exponential backoff — 1s, 4s, 16s, 64s, capped at 5 attempts — on `5xx`,
`429`, and connection errors. Honour `Retry-After` when present.

**Never retried:** `400` (bad mapping — a bug on our side), `401`/`403` (credentials),
`422` (validation). These go straight to the dead-letter queue, because retrying a
malformed payload just burns quota and hides the defect.

**Dead-letter.** A failed row keeps its full payload and the last error, and alerts. The
screening JSON on disk is the backstop: nothing is ever lost because the ATS was down, and
a drained DLQ can be replayed.

| ATS response | Worker action |
|---|---|
| `2xx` | Mark `sent`, record the returned ATS candidate id on the local record |
| `409 Conflict` | Treat as success — idempotent replay of a record already delivered |
| `429` | Backoff honouring `Retry-After` |
| `5xx`, timeout, connection error | Backoff and retry, up to 5 attempts, then DLQ |
| `4xx` (other) | DLQ immediately, alert — this is our bug, not theirs |

---

## 5. The reverse direction

Screening is not a one-way push. The ATS knows things the agent needs:

- **Job openings.** Which cities are actually hiring should come from the ATS. Today the
  list is hardcoded **twice** — `SKILL.md` for the conversation and `CITIES` in
  `tools/save_screening.py` for validation — so a sync has to feed both, or the tool
  rejects a city the skill just accepted. A nightly sync of open requisitions → service areas keeps
  the agent from screening candidates for a city that filled its roster last week.
- **Recruiter decisions.** A webhook on status change (`interview_scheduled`, `hired`,
  `rejected`) closes the loop, and is what makes the funnel measurable end to end —
  screened → interviewed → hired, not just screened.
- **Duplicate detection.** Query by phone before starting a screening. A candidate who
  applied three weeks ago should be greeted as a returning applicant, not re-screened from
  scratch.

The first is worth building early; it removes a class of embarrassing conversation. The
other two are follow-on work.

---

## 6. Data protection

Candidates are in Spain and Mexico, so **GDPR** and Mexico's **LFPDPPP** both apply.

- **Minimize.** The agent collects only what the screening criteria require. It should not
  ask for, and the record should not carry, date of birth, nationality, or a photo — none
  are screening criteria, and each is a discrimination risk as well as a compliance one.
- **Transparency — implemented.** The first message always discloses both that Lucía is a
  virtual assistant and that answers are stored for the hiring process
  (`prompt/instructions.py`, and stage 1 of `SKILL.md`) — the GDPR Art. 13 / LFPDPPP
  notice-at-collection requirement, visible in every committed transcript. What is still
  missing is a machine-readable consent record: the notice lives in the conversation, not
  as a timestamped field on the record the ATS receives.
- **Retention.** Once the ATS acknowledges the record, it is the system of record. Local
  screening JSON and conversation traces get a retention window (90 days is a defensible
  default) and are purged on a schedule — the current code has no expiry, which is fine for
  a demo and not fine in production.
- **Erasure.** A deletion request must reach the local screening record, the conversation
  trace, and the ATS. Since the ATS returns a candidate id that is stored on the local
  record, that id is the join key that makes deletion tractable.
- **Transport.** TLS. Credentials from a secret manager, never `.env` in a deployed
  environment. Least-privilege token: create and read candidates, nothing else.
- **Traces contain conversation content**, which means they contain personal data. They
  need the same retention and erasure treatment as the screening records — it is easy to
  scrub the obvious store and forget the observability one.

---

## 7. At 10K candidates/week

- 10k inserts/week is trivial for the ATS but not for its **rate limit** — Greenhouse
  Harvest allows on the order of a few requests/second. The worker is throttled and
  concurrency-capped, which the outbox makes straightforward: it is a queue, so slowing the
  drain is a config change and never candidate-facing latency.
- **Batch endpoints** where the vendor has them; a single batched call per minute beats
  10k individual posts.
- **Only qualified candidates need to be timely.** Rejected records can drain on a lower
  priority — nobody is waiting on them — which keeps the hot path short under load.
- The bottleneck at that volume is recruiter attention, not throughput. The integration's
  real job is that the qualified queue in the ATS is ordered and small enough to work
  through, which is a scoring problem, not a transport one.

---

## 8. Testing

Contract tests against a recorded ATS sandbox, in the same spirit as the existing
record/replay agent tests: capture real request/response pairs once, replay them in CI so
the mapping is verified on every change without touching a live ATS. The failure modes
worth explicit tests are the ones that only appear under stress — duplicate delivery on
retry, `409` on replay, and a `422` that must not be retried.
