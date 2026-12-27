# Execution plan

Agreed on 23 Dec 2026. Deadline: Sun 27 Dec 2026, 11:59 PM IST. We aim to finish earlier.

## Phases

| # | Phase | What gets built | Done when |
|---|---|---|---|
| 1 | TMS client (M2) | Per-key limiter, retries with backoff, 429 handling, paginator, idempotent write-back with an outbox table | respx tests pass, including "response lost, write succeeded" |
| 2 | Agent core (M3, M6) | IST date rules, language detection, rule parser, templates in 4 languages, state machine, STOP check, promise guard, PII masking | Unit tests pass for all nine outcomes |
| 3 | Eval hooks and harness (G1) | Database models and migration, both `/api/eval` endpoints, harness over the 300 samples | Harness reports outcome accuracy |
| 4 | First deploy | Backend on Render, database on Neon, hooks run against the live link | All outcomes pass live; webhook payload and Sunday error captured |
| 5 | Background jobs | Poller, webhook receiver, one reminder, hand-to-ops | A test NDR flows in, gets a reminder, then a handoff |
| 6 | Frontend (M5) | Customer chat, ops console: live list, filters, conversation view, takeover, metrics | Takeover silences the agent; metrics match the database |
| 7 | LLM fallback and extras (G2) | Gemini fallback, brand config, cost per rescued shipment | A test proves no PII reaches the LLM |
| 8 | Docs and submission (M1) | `docs/discovery.md`, README, final deploy, walkthrough notes | Definition of done is met |

Phases 1 to 4 cover the half of the score that is tested automatically, so they come first.

## Decisions

| # | Decision | Choice | Why |
|---|---|---|---|
| 1 | Customer channel | Web chat we build, opened from a link (no install) | It is the channel the problem statement names first; no third-party accounts. The channel code is thin (`api/chat.py` only passes text to the state machine), so another channel can be added beside it. |
| 2 | LLM fallback | Direct Gemini call with a JSON schema (`google-genai`), not ADK | One readable function; lighter on Render's free tier |
| 3 | Sunday or out-of-range day | Offer the next valid day and ask the customer to confirm | Nothing is written without a yes |
| 4 | Address without a landmark | Ask for the landmark before confirming | The NDR desk asked for it; all gold samples have one |
| 5 | Seeded NDRs | Ingest all 2,000; full sweep every 5 minutes | A sweep is 40 calls, about 2 minutes at our rate limit |
| 6 | Ops console access | Open, phone numbers masked on screen | Graders need no credentials; "no login" is a known gap |
| 7 | Bonus scope | Pincode check and native-script replies; no voice call | Both come with the mandatory work |
| 8 | Git | One commit per task; public GitHub repository added on 27 Dec | |
| 9 | "ruko" / "रुको" alone | Means "wait", not an opt-out | An opt-out cannot be undone; STOP and clear phrases still opt out at once |
| 10 | Swearing together with a request | Handle the request; close politely only when nothing is asked | An angry customer who names a day is a rescue |

## Changes from the first brief

- Rate limiter is a rolling 60-second window (25 requests), not a token bucket. The sandbox uses a
  fixed one-minute window of 30, and a token bucket can exceed that right after a burst.
- Retries are a plain loop instead of `tenacity`, because 429 needs its own wait (`Retry-After`).
