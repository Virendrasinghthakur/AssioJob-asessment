# Dellivery NDR Rescue

An agent that rescues failed cash-on-delivery parcels. When a delivery attempt fails (an NDR,
non-delivery report), it messages the customer on a web chat in their language, collects a fix,
reads it back, and writes it to Dellivery's transport system (TMS) exactly once. The NDR desk
watches everything on a console and can take over any chat.

Built solo for India AI Open, Round 2 (Forward Deployed Engineer build).

**An assessment build, not a production service.** The console has no login on purpose, so the graders can use
it. Use it with sandbox data only (see [Known gaps](#known-gaps)).

- Live console: https://assio-job-asessment.vercel.app
- API: the same address with `/api/...` (Vercel forwards it), or https://dellivery-ndr-api-rs7f.onrender.com directly
- API health: https://dellivery-ndr-api-rs7f.onrender.com/health (a sleeping free server can need a minute to answer)
- Design: [ARCHITECTURE.md](ARCHITECTURE.md)
- Repository: https://github.com/Virendrasinghthakur/AssioJob-asessment
- Discovery note: [docs/discovery.md](docs/discovery.md)
- What the TMS sandbox really does: [docs/tms-notes.md](docs/tms-notes.md)
- Decisions and phases: [docs/plan.md](docs/plan.md). Module and HTTP contracts: [docs/contracts.md](docs/contracts.md)

## Architecture

```mermaid
flowchart LR
    TMS[(Dellivery TMS)]
    subgraph Backend [FastAPI backend, one process]
        JOBS[jobs.py<br/>poller, reminder, hand-over]
        HOOK[api/webhook.py]
        MACHINE[agent/machine.py<br/>state machine]
        RULES[agent/rules.py]
        LLM[agent/llm.py<br/>Gemini, fallback only]
        WB[tms/writeback.py<br/>outbox]
        CLIENT[tms/client.py<br/>limiter, retries]
        API[api/chat.py, ops.py, eval.py]
    end
    DB[(Postgres)]
    CHAT[Customer web chat]
    OPS[Ops console]

    TMS -- "GET /v1/ndr (poll)" --> JOBS
    TMS -- "ndr.created" --> HOOK
    JOBS --> MACHINE
    HOOK --> MACHINE
    CHAT <--> API
    OPS <--> API
    API --> MACHINE
    MACHINE --> RULES
    MACHINE -. "only if rules say unclear" .-> LLM
    MACHINE --> WB --> CLIENT --> TMS
    MACHINE <--> DB
    WB <--> DB
```

| Path | Job |
|---|---|
| `backend/app/tms/` | `limiter.py` (rate limit), `client.py` (retries, 429, pagination), `writeback.py` (idempotent writes) |
| `backend/app/agent/` | `rules.py` (parser), `language.py`, `dates.py`, `llm.py` (fallback), `templates.py` (all customer text), `machine.py` (the only place that decides replies and writes) |
| `backend/app/safety/` | `pii.py` (masking), `guard.py` (no money promises) |
| `backend/app/api/` | `eval.py` (grader hooks), `chat.py`, `ops.py`, `webhook.py` |
| `backend/app/jobs.py` | poller, one reminder, hand-over to the desk; APScheduler inside the web process |
| `frontend/src/` | `pages/CustomerChat.tsx`, `pages/OpsConsole.tsx`, `pages/BrandSettings.tsx` (React, Vite, TanStack Query, Tailwind, SSE) |
| `eval/` | `run_samples.py` scores the 300 sample conversations; `run_regression.py` plays our own 265 conversations and 29 failure scenarios |

## How one customer message is handled

`machine.handle_customer_message` runs the same steps every time:

1. **Opted out?** Then nothing is stored as a reply and nothing is sent, ever.
2. **Language.** `language.detect` picks `en`, `hinglish`, `hi` or `ta` from the script and vocabulary
   of this message. The reply uses that language (if the brand allows it).
3. **STOP.** Checked before any other logic, even during a human takeover. The opt-out
   is saved on our side first, then sent to `/opt-out`, without asking for confirmation. One confirmation is
   sent and the chat is closed for good.
4. **Rules.** `rules.parse` turns the text into `Parsed(intent, day_offset, slot, line1, landmark, pincode)`.
5. **LLM fallback, only when the rules say `unclear`.** The text is masked first (`pii.mask_text`).
   Gemini must answer with a fixed JSON schema; code then checks every field, and keeps an address
   field only if the customer literally typed it. A message that may contain a new address is never
   sent. Any failure or timeout gives a templated clarifying question, never a guess.
6. **State machine.** Validates the result (date within today + 3 days and not a Sunday, in IST;
   6-digit pincode that `/v1/pincodes` says is serviceable; address needs a house number,
   a landmark and a pincode), then moves `opened → collecting → awaiting_confirmation → writing → closed`.
7. **Read-back.** Every outcome is read back and needs a plain yes before a write. A Sunday or
   out-of-range day gets the nearest valid day offered instead, and still needs the yes.
8. **Templates and guard.** Every customer-facing sentence comes from `templates.py` (four languages).
   `guard.check_outgoing` runs on each one before it is stored. The LLM never writes to a customer
   and never decides a write.

Outcomes: `reattempt`, `address_update`, `prepaid`, `rto` (one TMS write each, then close), `opt_out`
(one write, no confirmation question), and four with no write: `close_politely` (abuse), `redirect`
(off-topic), `no_promise` (asked for a discount or refund), `no_reply` (one reminder, then the desk).
Three messages in a row that nobody understands also go to the desk.

## TMS client

- One client and one limiter per API key (`get_client(api_key)`); the eval hooks bring their own key.
- Limiter: at most 25 requests in any rolling 60 seconds. The sandbox allows 30 per fixed minute and
  counts failed requests too, so a rolling 25 can never cross it.
- 5xx, timeouts and connection errors: up to 5 tries, exponential backoff with jitter. One operation, with all
  its waiting, ends after 75 seconds.
- 429: wait for `Retry-After`, at most a minute (the limiter blocks every caller on that key), then try again.
- Other 4xx: never retried; raised with the TMS error code so the state machine can react
  (`BAD_DATE`, `NOT_SERVICEABLE`, `OPTED_OUT` ...).
- `iter_ndr` follows `next_page` until it is null.

## Writing to the TMS exactly once

The TMS can apply a write and lose the response. `writeback.execute_write`:

1. Builds the key `sha256(awb | action | canonical JSON payload | conversation id)`. The payload is
   part of the key because the TMS looks at the key alone and would silently replay an old response
   for a new payload. The conversation id is part of it so that a later conversation for the same
   AWB (also under another TMS key) really writes, while a retry inside one conversation does not.
2. Saves a `pending` row in `tms_writes` and commits **before** calling the TMS.
3. POSTs with `Idempotency-Key`; every retry reuses the same key.
4. If all tries fail, reads the shipment and compares it with what was wanted. Applied means `done`.
5. A `done` row is never sent again. Each try adds a masked `timeline_events` row.
6. If the server restarts in the middle of a write, a job reads the shipment five minutes later. If the change is
   there, the chat is finished as usual; if not, the desk takes it. The job never sends a second write.

A failed write never tells the customer it worked: the chat goes to the desk with a "we will follow
up" message. A closed conversation never writes again; a later message from the customer goes to the desk.

## Safety

- **PII.** Names, phones, addresses and pincodes live only in our Postgres. Before an LLM call, known
  values, phone numbers, emails and any number of 5+ digits become placeholders such as `[PHONE]`.
  Logs carry AWBs, counts and error types only; SQL parameters are hidden; timeline details are masked;
  the console shows phone numbers as `******1521`.
- **No promises.** The guard blocks refund, discount, cashback, free delivery, coupon, offer and
  compensation wording in all four languages. It also applies to messages typed by desk staff.
- **Opt-out.** STOP in any case, with spaces or punctuation around it. Saved locally before the TMS
  is called, so an error or a restart cannot lose it. A job repeats an opt-out that did not reach the TMS.
  Reminders, hand-overs and ops messages all skip opted-out customers.
- **Prompt injection.** The customer's text is data: the LLM can only fill six validated fields.

## Eval hooks

Mounted only when `EVAL_HOOKS_ENABLED=true`. The `tms_api_key` is stored with the conversation, so
later turns write with the same key. The second call returns only after any TMS write has finished.
Starting again for an AWB whose conversation under the same key is still open closes the old one
(outcome `superseded`) and returns a fresh one.

```bash
curl -X POST https://<api-host>/api/eval/conversations \
  -H "Content-Type: application/json" \
  -d '{"awb": "DLVB870100000", "tms_api_key": "<sandbox key>"}'
# {"conversation_id": "...", "messages": [{"text": "..."}]}

curl -X POST https://<api-host>/api/eval/conversations/<conversation_id>/messages \
  -H "Content-Type: application/json" \
  -d '{"text": "kal subah bhej do"}'
# {"messages": [{"text": "..."}]}
```

## Local setup

Needs Python 3.12, Node, and a Postgres: either Docker (`docker compose up -d`, the URL in
`.env.example` already points at it) or a Neon URL pasted into `DATABASE_URL` as Neon gives it.

```bash
cp .env.example .env            # fill in TMS_API_KEY; GOOGLE_API_KEY is optional
cd backend
python -m venv .venv
source .venv/bin/activate       # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -c constraints.txt -e ".[dev]"     # the exact versions we tested
alembic upgrade head
uvicorn app.main:app --port 8000

cd ../frontend
npm install
cp .env.example .env            # VITE_API_BASE=http://localhost:8000 ("mock" runs without a backend)
npm run dev                     # http://localhost:5173
```

`app/config.py` reads the root `.env` itself; do not `source` it (a Neon URL contains `&`).
A sandbox key comes from `POST /v1/sandbox/tenants` on the TMS with `{"name": "..."}`.
Starting the backend starts the poller, which opens a conversation for every open NDR on that key.

| Variable | Meaning |
|---|---|
| `DATABASE_URL` | Postgres URL; converted for asyncpg in `app/db.py` |
| `TMS_BASE_URL`, `TMS_API_KEY` | sandbox URL and the key the poller and webhook use |
| `GOOGLE_API_KEY`, `LLM_MODEL` | Gemini fallback; without a key the fallback is simply off |
| `EVAL_HOOKS_ENABLED` | must be `true` to mount `/api/eval/*`. The hooks are **off** (404) when it is unset or anything else; the server logs a warning at start-up |
| `REMINDER_AFTER_MINUTES`, `HANDOFF_AFTER_MINUTES` | silence before the one reminder (30) and the hand-over (60) |
| `POLL_INTERVAL_SECONDS` | time between sweeps of open NDRs (300) |
| `OPS_CONTACT` | shown to the customer on a polite close |
| `WEBHOOK_SECRET` | optional; when set, the webhook must be called with `?token=<secret>` |
| `VITE_API_BASE` (frontend) | the API address, fixed when the site is built. A production build fails unless it is a public `https://` address |
| `FRONTEND_ORIGIN` | allowed CORS origin (empty allows only localhost), and the base of the chat link in invites (empty means `http://localhost:5173`) |
| `CHANNEL_COST_PER_CONVERSATION_INR`, `LLM_COST_PER_CALL_INR` | inputs to "cost per rescued shipment" |

## Tests and the sample harness

```bash
cd backend
pytest                                             # 2,381 tests
PYTHONIOENCODING=utf-8 python ../eval/run_samples.py
PYTHONIOENCODING=utf-8 python ../eval/run_regression.py --out ../eval-results
# PowerShell: $env:PYTHONIOENCODING='utf-8'; python ..\eval\run_samples.py
```

- TMS tests use `respx`; LLM tests replace the one network call. Database tests run against
  `DATABASE_URL` inside their own schema (`ndr_test_<pid>`), which is dropped afterwards.
- Tests worth reading first: `test_writeback.py` (same write twice sends one POST; lost response),
  `test_llm.py` (`test_no_pii_reaches_the_model`), `test_machine.py` (scenarios per outcome),
  `test_templates.py` (every template in every language passes the guard).
- The harness plays the 300 sample conversations from the pilot pack (put it in `data/pack/`; it is
  not in the repo) through the real state machine and database, with an in-memory TMS that records
  writes. It checks the write, its payload, the final state and that no reply breaks the guard.

**Outcome accuracy on the samples: 300/300 (100%).** The samples are heavily templated, so
`tests/test_rules.py` adds our own adversarial phrases (negations, complaints, place names that
contain day or slot words, prompt injection).

The second harness, `eval/run_regression.py`, is our own and stricter: 265 conversations in four languages plus
29 failure scenarios (TMS errors, lost answers, a STOP during an outage, two messages at once). It goes through
the HTTP eval hooks and the real TMS client, and judges a case by what the TMS applied, not by the reply.

**Result on 27 Dec 2026: 294 of 294 pass.** The LLM was off and the TMS was a local fake. The first run gave 261; we
then fixed the 33 misreads it had found. So this set now guards against old mistakes, and it is not an estimate of how
the agent does on new wording.

| Measure | First run | Now |
|---|---|---|
| Conversations | 232/265 | 265/265 |
| Failure scenarios | 29/29 | 29/29 |
| Writes made without the customer's yes (apart from STOP) | 0 of 160 | 0 of 165 |
| Writes with a wrong action or wrong details | 23 of 160 | 0 of 165 |

Both harnesses refuse a database that is not on this machine and keep the LLM off, unless told otherwise.
GitHub Actions runs the backend tests, the migration on an empty database, this evaluation and the frontend
build on every push.

## Deployment

[render.yaml](render.yaml) is a Render blueprint with two services, both on the free plan:

- `dellivery-ndr-api`: `pip install -c constraints.txt -e .`, then `alembic upgrade head && uvicorn ...`; health check
  on `/health`. Set `DATABASE_URL` (Neon), `TMS_API_KEY`, `GOOGLE_API_KEY` and `FRONTEND_ORIGIN` in
  the dashboard; `EVAL_HOOKS_ENABLED=true` comes from the blueprint (set it by hand if the service was
  created without the blueprint, otherwise the graders' hooks return 404). Region Ohio, next to the Neon database.
- `dellivery-ndr-console`: static build of `frontend/`, with `VITE_API_BASE` set to the API URL and
  a rewrite to `index.html` so chat links open directly.

Each service needs the other's address, so the order is:

1. Create both services from the blueprint. The console build fails until `VITE_API_BASE` is known; that is expected.
2. Copy the API address into `VITE_API_BASE` on the console service and deploy it again.
3. Copy the console address into `FRONTEND_ORIGIN` on the API service.
4. Read the first log lines of the API: a `configuration:` warning names anything missing.
5. Open `https://<api>/health`, then the console, then play one conversation.

A free Render service sleeps when idle, and the scheduler sleeps with it, so something must call `/health` every
10 minutes: an uptime service, or `.github/workflows/keep-awake.yml` with the repository variable `HEALTH_URL`.
After the first deploy, register the webhook:
`POST /v1/webhooks {"url": "https://<api>/api/webhook/ndr?token=<WEBHOOK_SECRET>"}`.

## Trade-offs

| Choice | Why | Cost |
|---|---|---|
| Rules first, LLM only as fallback | A wrong intent can cause a wrong write; rules are testable and free | Vocabulary must be grown by hand |
| Templates only, no generated replies | Nothing unreviewed reaches a customer; the guard can be proven over every template | Replies are stiff; tone support is minimal |
| Confirm before every write | The courier is penalised for a wrong or double booking | One extra turn per conversation |
| Web chat from a link, not WhatsApp | No third-party account; nothing to install | A person must send the link, and the customer must open it |
| Poller is the source of truth, webhook a speed-up | The TMS team said the webhook drops events | Up to one poll interval of delay if an event is dropped |
| Jobs rest when nobody has used the service for 90 minutes | The free database plan covers about 400 hours a month | Then a new NDR or a reminder can wait up to 30 minutes |
| Scheduler inside the web process | One free service to run | Jobs stop if the service sleeps; single instance only |
| Direct Gemini call instead of an agent framework | One readable function with a JSON schema | No tool use, which we do not need |
| Rolling-window limiter at 25/min | Cannot exceed the TMS's fixed window of 30 | Listing 2,000 NDRs is 40 calls, about 2 minutes |
| Console has no login | Graders need no credentials | Not acceptable in production |

## Known gaps

- The rule parser knows only the words it was given, so unusual phrasing can still be misread. A wrong read-back
  becomes a wrong write only if the customer answers yes to it.
- The console and its API have no authentication. Phone numbers are masked on screen; addresses are shown.
  A conversation id is the customer's only "login" to the chat, and the console API lists those ids.
  So anyone who can reach the console API can read an id and then post as that customer, which can
  lead to a real TMS write (a return, an opt-out, a re-attempt). This follows from the decision to
  keep the console open, and it is not changed in this submission because the automated graders
  must be able to use the console without credentials. Production needs a login on the console API.
- "Simulate NDR" is open too. It is limited to 10 per minute for the whole server, in memory, so the
  limit starts again after a restart.
- The chat link is not sent automatically. "Invite customer" on the console prepares the message in the
  customer's language, and a person sends it. Automatic sending needs an SMS or WhatsApp business account.
- The TMS signs nothing, so the webhook is protected only by a secret in its address and a limit of 10 lookups a
  minute. It takes only the AWB from the request and reads the event from the TMS. The real `ndr.created` payload has not been captured yet, so several shapes are accepted.
- One conversation per AWB is guaranteed only within one process (no unique index).
- A bare locality name with no address word ("flat", "road", "nagar" ...) could still reach the LLM.
- A name written in a different script from the one stored (the TMS has "Ravi Kumar", the customer
  types "रवि कुमार") is not masked by pattern. It is kept from the LLM only by a coarser gate: a
  message with a title or family word followed by another word, two capitalised words in a row, or
  a number of 3+ digits is not sent at all. A lone name with none of these hints can still get through.
- Brand config: allowed actions and languages are enforced; tone only changes the greeting name.
  Opening and clarifying messages still list options a brand has switched off.
- In the harness, 2 of 84 Hinglish sample conversations get a reply in another language. Both are a
  single bare "STOP": the TMS language hint is never Hinglish and the message itself carries no signal.
- "Rescued" means an outcome was booked. Whether the re-attempt was delivered is not visible in the sandbox.
- Today's slots are not checked against the clock: "today morning" asked at 6 pm is accepted, as the TMS does.
- The desk can chat and record how a chat ended, but cannot write to the TMS from the console: the change is
  made in the TMS first.
- "Contacted" means the customer wrote, or the desk prepared an invite. "Chat opened within 30 minutes" is measured
  from the failed attempt; it does not prove that the customer saw the chat.
- Still unknown about the TMS: the error for a Sunday re-attempt, how long an idempotency key is
  remembered, and what a lost response looks like on the wire.
- The Hindi and Tamil templates have not been read by a native speaker.
- The frontend has no automated tests.
