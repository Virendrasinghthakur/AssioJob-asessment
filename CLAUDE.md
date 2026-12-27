# Dellivery NDR Rescue: workspace brief

This file is the project brief for the coding agent. Put it in the repo root as `CLAUDE.md`. It also works unchanged as `AGENTS.md` for other agents.

## 1. What we are building

India AI Open, Round 2, Forward Deployed Engineer build. Solo. **Deadline: Sun 27 Dec 2026, 11:59 PM IST.**

Dellivery is a courier company. About 18% of cash-on-delivery (COD) orders fail on the first attempt. Each failure is an NDR (non-delivery report). If nobody fixes it, the parcel returns to the seller (RTO), costing the brand ₹150 to ₹200.

We build an AI agent that:

1. Reads NDR events from Dellivery's transport system (TMS).
2. Messages the customer on a web chat, in their language.
3. Collects a fix: new slot, corrected address, switch to prepaid, or confirmed return.
4. Confirms it back to the customer, then writes it to the TMS.
5. Shows everything on an ops console with human takeover and metrics.

Flow: TMS (poll + webhook) → orchestrator → web chat → TMS write-back → ops console.

## 2. How we are scored

| Area | Points |
|---|---|
| Discovery note | 10 |
| TMS integration (retries, limits, pagination, idempotency) | 15 |
| Conversation agent (right outcome, 4 languages, edge cases) | 20 |
| Write-back (correct, idempotent, full timeline) | 15 |
| Ops console (usable, takeover, metrics) | 15 |
| Safety (PII masking, no false promises, opt-out) | 10 |
| Engineering (deployment, docs, tests) | 15 |
| Bonus, working live | +30 |

50% is the live project, tested automatically. 50% is a 20-minute walkthrough of the code. Mandatory items count only if they work on the live link.

## 3. Rules for the coding agent

- **The owner must understand every line.** Prefer plain, readable Python over clever code. After each task, summarise what changed and why in a few lines.
- Work in small steps. One task, its tests, then one commit.
- Do not add a dependency that is not listed here without asking.
- Backend versions are pinned in `pyproject.toml` and `constraints.txt`; change both together.
- Never commit secrets. Keys live in `.env`; keep `.env.example` current.
- Never print or log a real phone number, name or address. Use the masking helper.
- The LLM never decides a TMS write. It only turns text into a structured outcome. Code validates and writes.
- If the TMS behaves differently from this file, trust the TMS, then update this file.
- The repo must be public and created after 21 Dec 2026.

## 4. Stack

**Backend**
- Python 3.12, FastAPI, Uvicorn
- SQLAlchemy 2 (async) + asyncpg, Alembic
- Postgres (Neon free tier in production, Docker locally)
- httpx (async) for the TMS client. Retries are a plain loop, not `tenacity`, because a 429 needs its own wait (`Retry-After`)
- APScheduler, running inside the web app, for polling and reminders
- Direct Gemini call with a JSON schema (`google-genai`), not ADK (decision 2 in `docs/plan.md`), with a Gemini Flash-Lite model on the free tier
- pytest, pytest-asyncio, respx

**Frontend**
- React + TypeScript, Vite, TanStack Query, Tailwind, React Router
- Server-sent events for live updates

**Hosting (all free)**
- Backend: Render free web service, kept awake by an uptime pinger on `/health`
- Database: Neon
- Frontend: Render static site

## 5. Repo layout

```
.
├── CLAUDE.md
├── README.md
├── render.yaml               # Render blueprint: API web service + static site
├── docs/
│   ├── discovery.md          # M1, max 2 pages
│   ├── tms-notes.md          # what we learn by probing the sandbox
│   ├── plan.md               # phases and decisions
│   ├── contracts.md          # module interfaces and the HTTP API for the frontend
│   ├── progress.md           # handoff notes
│   └── walkthrough-notes.md
├── backend/
│   ├── pyproject.toml
│   ├── alembic/
│   ├── app/
│   │   ├── main.py           # FastAPI app, routers, scheduler start
│   │   ├── config.py         # settings from env
│   │   ├── db.py
│   │   ├── models.py         # SQLAlchemy models
│   │   ├── events.py         # in-process pub/sub behind the SSE streams
│   │   ├── tms/
│   │   │   ├── client.py     # retries, backoff, rate limit, pagination
│   │   │   ├── limiter.py    # rolling 60-second window, one per API key
│   │   │   └── writeback.py  # outbox + idempotent writes
│   │   ├── agent/
│   │   │   ├── language.py   # detect en / hinglish / hi / ta
│   │   │   ├── rules.py      # rule-based parser (first choice)
│   │   │   ├── outcome.py    # the `Parsed` structure rules and LLM both return
│   │   │   ├── llm.py        # Gemini call (fallback only)
│   │   │   ├── templates.py  # every customer-facing message
│   │   │   ├── machine.py    # conversation state machine
│   │   │   └── dates.py      # IST dates, Sunday and 3-day rules
│   │   ├── safety/
│   │   │   ├── pii.py        # masking for prompts and logs
│   │   │   └── guard.py      # blocks refund / discount promises
│   │   ├── api/
│   │   │   ├── eval.py       # test hooks, behind EVAL_HOOKS_ENABLED
│   │   │   ├── chat.py       # customer web chat
│   │   │   ├── ops.py        # console: list, takeover, metrics, brand config
│   │   │   └── webhook.py    # ndr.created receiver
│   │   └── jobs.py           # poller, reminder, hand-to-ops
│   └── tests/
├── frontend/
│   └── src/                  # pages: CustomerChat, OpsConsole
├── eval/
│   └── run_samples.py        # G1 harness over the 300 conversations
├── data/pack/                # pilot pack, gitignored
├── docker-compose.yml        # local Postgres
└── .env.example
```

## 6. Environment variables

```
DATABASE_URL=postgresql+asyncpg://...
TMS_BASE_URL=https://d2fx6o52qv8n2b.cloudfront.net
TMS_API_KEY=                 # from POST /v1/sandbox/tenants
GOOGLE_API_KEY=              # Google AI Studio, free tier
LLM_MODEL=                   # a Flash-Lite model id; empty uses the default in app/agent/llm.py
EVAL_HOOKS_ENABLED=true
REMINDER_AFTER_MINUTES=30
HANDOFF_AFTER_MINUTES=60
POLL_INTERVAL_SECONDS=300    # one full sweep is 40 calls, about 2 minutes at our rate limit
OPS_CONTACT=                 # shown to customers on polite close
WEBHOOK_SECRET=              # optional; the webhook URL then needs ?token=<secret>
FRONTEND_ORIGIN=
CHANNEL_COST_PER_CONVERSATION_INR=0   # cost model for "cost per rescued shipment"
LLM_COST_PER_CALL_INR=0.01
```

`app/config.py` reads the `.env` file in the repo root by itself. Do not `source` it in a shell: a Neon URL contains `&`.

## 7. Local setup

```bash
# database (or put a Neon URL in DATABASE_URL and skip this)
docker compose up -d

# backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
cp ../.env.example ../.env        # then fill it in
alembic upgrade head
uvicorn app.main:app --reload

# frontend
cd frontend
npm install
npm run dev

# tests
cd backend && pytest
```

Create a sandbox key once:

```bash
curl -X POST "$TMS_BASE_URL/v1/sandbox/tenants" \
  -H "Content-Type: application/json" -d '{"name":"virendra-dev"}'
```

It returns 201 with `{"tenant_id", "api_key", "ndr_events": 2000}`. The response shape is recorded in `docs/tms-notes.md`; the key itself goes in `.env` only.

## 8. TMS sandbox reference

Auth: `Authorization: Bearer <key>`. Limit: 30 requests per minute per key (a fixed one-minute window; failed requests count too). Over the limit it returns 429 with `Retry-After`. It returns random 5xx errors; retry those. Each key gets its own copy of the 2,000 NDR events.

| Method | Path | Body / params |
|---|---|---|
| GET | `/v1/ndr` | `status` (open, closed), `page`, `per_page` (default 50, capped at 50), `awb` |
| GET | `/v1/shipments/{awb}` | status and timeline |
| POST | `/v1/shipments/{awb}/reattempt` | `date` (YYYY-MM-DD), `slot`, `note` |
| POST | `/v1/shipments/{awb}/address` | `line1`, `landmark`, `city`, `pincode` |
| POST | `/v1/shipments/{awb}/payment-mode` | `mode`: `prepaid` |
| POST | `/v1/shipments/{awb}/rto` | `reason` |
| POST | `/v1/shipments/{awb}/opt-out` | `{}` |
| GET | `/v1/pincodes/{pincode}` | serviceability |
| POST | `/v1/webhooks` | `url`; receives `ndr.created` |
| POST | `/v1/sandbox/ndr` | `reason_code`, `language`, `customer_name` (creates a test NDR) |

Pagination: `next_page` is null on the last page.
Writes accept an `Idempotency-Key` header. Without it the TMS does not dedupe. The key alone decides: the same key with a different payload replays the old response and ignores the new payload.

Response shapes for every endpoint and the error codes (`BAD_DATE`, `BAD_SLOT`, `BAD_PINCODE`, `NOT_SERVICEABLE`, `OPTED_OUT` ...) are recorded in `docs/tms-notes.md`. Two findings that shape the code: a re-attempt write after an RTO succeeds, so a closed conversation must never write again; and only `/v1/ndr` carries the customer's name and phone.

**Still unknown (see "Still open" in `docs/tms-notes.md`):** the error for a Sunday re-attempt, the webhook payload, how long an idempotency key is remembered, what a lost response looks like.

### Client requirements (M2)

- One client instance per API key. The eval hooks pass their own `tms_api_key`, so never assume a single global key.
- Rolling-window limiter: at most 25 requests in any 60 seconds per key, leaving headroom. (Not a token bucket: the sandbox uses a fixed one-minute window of 30, and a token bucket can exceed that right after a burst.)
- Retry on 5xx, timeouts and connection errors: exponential backoff with jitter, max 5 tries. On 429, sleep for `Retry-After`.
- Do not retry 4xx other than 429.
- A paginator that follows `next_page` until null.

### Idempotent write-back (M2, M4)

The test TMS sometimes loses the response to a write that succeeded.

1. Build the key: `sha256(awb | action | canonical JSON payload | conversation id)`. One confirmed outcome of one conversation always gives the same key, so a retry is deduplicated. A later conversation for the same AWB (a changed mind, or the same AWB under another TMS key) gets its own key and really writes.
2. Insert a row in `tms_writes` with status `pending` before calling the TMS.
3. POST with the `Idempotency-Key` header. Retries reuse the same key.
4. If the outcome is still uncertain, GET the shipment and check whether the change is there.
5. Mark the row `done` or `failed`. A `done` row is never sent again.

## 9. Test hooks (exact contract)

Enabled only when `EVAL_HOOKS_ENABLED=true`. Do not change paths or field names.

**`POST /api/eval/conversations`**
Request: `{"awb": "...", "tms_api_key": "..."}`
Reads that shipment's NDR from the TMS with the given key and starts the conversation.
Response: `{"conversation_id": "...", "messages": [{"text": "..."}]}`

**`POST /api/eval/conversations/{id}/messages`**
Request: `{"text": "..."}`
Delivers one customer message. Returns only after the agent has finished acting on it, **including any TMS write-back**.
Response: `{"messages": [{"text": "..."}]}`

Store the `tms_api_key` with the conversation so later turns write with the same key. The graders play customers in English, Hinglish, Hindi and Tamil, then check the TMS.

The start hook always returns a new conversation. If the same AWB under the same key still has an open one, that one is closed with the outcome `superseded` (no reminder, no agent reply except to STOP, not counted as resolved or rescued). Conversations for the same AWB under another key are left alone.

## 10. Domain rules

**Reason codes:** `CUSTOMER_NOT_REACHABLE`, `ADDRESS_ISSUE`, `FUTURE_DELIVERY_REQUESTED`, `CUSTOMER_REFUSED`, `COD_NOT_READY`.

**Languages:** `en`, `hinglish` (Hindi in Roman script), `hi` (Devanagari), `ta` (Tamil script). `preferred_language` on the NDR is empty for about 31% of events and is never `hinglish`. Use it only for the opening message; after that, reply in the language of the customer's last message.

**Re-attempts:** date from today to 3 days ahead, in IST. No Sundays. Slots: `morning`, `afternoon`, `evening`. "Tomorrow" is offset 1, "day after tomorrow" / "parso" / "நாளை மறுநாள்" is offset 2.

**Decided (decision 3 in `docs/plan.md`):** if the day asked for is a Sunday or out of range, we offer the next valid day and ask the customer to confirm. Nothing is written without a yes. The pack does not say what the graders expect here.

**Address:** need `line1` (with house number), `landmark`, and a 6-digit `pincode`. Reject a pincode that is not 6 digits or that `/v1/pincodes/{pincode}` says is not serviceable, and ask again. Call the pincode check before writing the address. (The TMS itself requires only `line1` and `pincode`; collecting a landmark is our stricter rule, decision 4.) We ask for the landmark once; if the customer says there is none, we go on without it, read the address back as "no landmark" and leave the field out of the write.

**Confirmation:** read the outcome back and wait for a yes before any write, except opt-out.

**Outcomes and what to write:**

| Outcome | Trigger | TMS write | Then |
|---|---|---|---|
| `reattempt` | customer gives day + slot, confirms | `/reattempt` | close |
| `address_update` | new address, valid pincode, confirms | `/address` | close |
| `prepaid` | wants to pay online, confirms | `/payment-mode` | close |
| `rto` | does not want it / never ordered, confirms | `/rto` | close |
| `opt_out` | says STOP | `/opt-out` | confirm once, never message again |
| `close_politely` | abuse with no delivery request in it | none | no argument, give ops contact, close |
| `redirect` | off-topic | none | steer back to the delivery, stay open |
| `no_promise` | asks for discount or refund | none | decline, offer re-attempt or return, stay open |
| `no_reply` | silence | none | one reminder, then hand to ops |

**Safety (M6):**
- STOP is checked first, before any other logic, in any case and with surrounding spaces.
- Customer-facing text comes only from `templates.py`. No free-form LLM text goes to a customer.
- `guard.py` blocks any outgoing message that mentions a refund, discount, cashback or free delivery as an offer.
- `pii.py` replaces names, phone numbers, addresses and pincodes with placeholders before any LLM call or log line. Code puts real values back afterwards.
- The Gemini free tier may use prompts to improve Google's products, so nothing unmasked may reach it.

## 11. Agent design

Order for each customer message:

1. STOP check. (In `machine.py` the language is detected one line earlier, only so that the opt-out confirmation is in the customer's language; nothing can prevent the opt-out.)
2. Detect language.
3. `rules.py` tries to parse: yes/no, day and slot, pincode, address parts, prepaid intent, refusal, abuse, discount or refund demand.
4. Only if rules cannot decide: mask the text, call Gemini, get back a strict JSON outcome. A message that may contain a new address is never sent to the LLM.
5. If the LLM is rate-limited or fails: send a templated clarifying question. Never guess.
6. The state machine validates the outcome and picks the reply template.

States: `opened → collecting → awaiting_confirmation → writing → closed`, plus `handed_to_ops` and `opted_out`. When a human has taken over, the agent does not reply.

Structured outcome (the only thing the LLM may return):

```json
{
  "intent": "reattempt | address_update | prepaid | rto | abuse | off_topic | promise_request | confirm | deny | unclear",
  "day_offset": 1,
  "slot": "morning",
  "line1": null,
  "landmark": null,
  "pincode": null
}
```

## 12. Data model (first pass)

- `shipments`: awb, ndr_id, brand, reason_code, payment_mode, city, language hint, tms key reference
- `conversations`: id, awb, state, language, outcome, human_takeover, opted_out, created_at, resolved_at
- `messages`: conversation_id, sender (agent, customer, ops), text, created_at
- `timeline_events`: awb, type, detail (JSON, masked), created_at
- `tms_writes`: awb, action, payload, idempotency_key (unique), status, attempts
- `brand_config`: brand, tone, allowed_actions, languages (G2)

Customer PII is stored in our own database only. It is masked in logs and in anything sent to the LLM.

## 13. Build order

**Day 1 (Tue 22 Dec)**
- [x] Repo, layout, Docker Postgres, Alembic, `/health`
- [x] Create a sandbox key; probe every endpoint; write `docs/tms-notes.md`
- [x] TMS client: limiter, retries, pagination, tests with respx
- [x] `docs/discovery.md` draft

**Day 2 (Wed 23 Dec)**
- [x] Models and migrations
- [x] Language detection, date rules, rule parser, templates in 4 languages
- [x] State machine
- [x] Eval hooks working end to end for `reattempt`

**Day 3 (Thu 24 Dec)**
- [x] All outcomes with idempotent write-back and timeline
- [x] PII masking, promise guard, STOP
- [x] LLM fallback (direct Gemini call, not ADK)
- [x] `eval/run_samples.py` over the 300 conversations; fix failures
- [ ] Deploy backend and database; run the hooks against the live link

**Day 4 (Fri 25 Dec)**
- [x] Poller, webhook receiver, reminder and hand-to-ops jobs
- [x] Customer web chat
- [x] Ops console: live list, filters, conversation view, takeover, metrics

**Day 5 (Sat 26 Dec)**
- [x] Brand config (G2), cost per rescued shipment (G1)
- [x] Bonus: pincode serviceability surfaced in chat, native-script replies
- [ ] README, tests green, final deploy

**Sun 27 Dec:** buffer, live checks, walkthrough practice, submit early.

## 14. Definition of done

- Both eval hooks pass on the live link for all nine outcomes in all four languages.
- Running the same write twice produces one TMS change.
- The sample harness reports outcome accuracy, and the number is in the README.
- No real phone number, name or address appears in logs or LLM prompts (there is a test for this).
- The console shows contacted, resolved, rescued %, and time to resolve.
- `docs/discovery.md` is 2 pages or fewer.
- The README explains setup, architecture, trade-offs and known gaps.

## 15. Pilot pack facts

- 2,000 NDR events, all COD. Not reachable 757, address issue 462, future delivery 270, refused 266, COD not ready 245.
- 300 sample conversations with gold outcomes: reattempt 97, address_update 55, prepaid 31, rto 26, no_reply 21, close_politely 20, redirect 18, no_promise 17, opt_out 15.
- 11 samples give a 5-digit pincode first, then correct it.
- The samples are heavily templated (4 addresses, 4 landmarks). The hidden conversations will vary, so add our own varied test phrases.
- Client targets: reach within 30 minutes, RTO 31% to below 24%, re-attempt success above 70%, median resolve under 2 hours, cost per rescued shipment under ₹10.
