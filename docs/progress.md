# Progress and handoff

Last updated: Sun 27 Dec 2026, evening. Deadline: Sun 27 Dec 2026, 11:59 PM IST.

Read this first when resuming in a new session. Then read `CLAUDE.md` (the brief), `docs/plan.md`
(phases and decisions), `docs/contracts.md` (module interfaces and the HTTP API) and `docs/tms-notes.md`
(how the TMS behaves).

## Where we are

| Phase | Status |
|---|---|
| 1. TMS client, limiter, idempotent write-back | Done. Idempotency key now includes the conversation id |
| 2. Agent core: dates, language, rules, templates, state machine, guard, PII | Done. Parser hardening finished |
| 3. Eval hooks and sample harness | Done. 300/300 outcomes; Hinglish replies 82/84 in the right language |
| 4. First deploy | **Not started.** The repo is public on GitHub; Render needs the owner |
| 5. Poller, reminder, hand-over, webhook | Done, run in a real server process |
| 6. Frontend and its APIs | Done, run against the real backend and the real TMS sandbox |
| 7. LLM fallback, brand config, cost metric | Done |
| 8. Docs and submission | README, CLAUDE.md, discovery and walkthrough notes written |

Test suite: 2,337 tests, all passed on Sun 27 Dec against a local Postgres (about two and a half minutes). Samples: 300/300.
Our own evaluation (`eval/run_regression.py`): 261/294. The 33 failures are parser misreads in `agent/rules.py`, not
fixed yet, so the evaluation step in GitHub Actions is red.

## Done on 25 and 26 Dec

- Parser hardening: all 13 confirmed misreads fixed, 185 adversarial phrases in four languages.
  Known misreads left: "deliver mat karna kal" (time after the verb) and "don't send the bill" give rto;
  "Paytm Mall" and "UPI Chowk" give prepaid; "it is 5 pm now" gives an evening re-attempt.
- First real local run. Fixed: CORS open to every origin when `FRONTEND_ORIGIN` was empty, search text in
  the access log, city search, a dropped quick reply in the chat page, console reload storms.
- Skipped write: the idempotency key was the same across conversations and TMS keys, so a later
  conversation (or another tenant) confirming an outcome already written was answered from our own
  `done` row. The key is now `sha256(awb|action|payload|conversation id)`.
- Duplicate conversations: starting again for an AWB under the same TMS key closes the open
  conversation with the outcome `superseded` and returns a fresh one.
- All 2,000 seeded NDRs are ingested into the Neon database (2,023 conversations with the simulated ones).

- 26 Dec: "Invite customer" on the console (prepares the chat link message; a person sends it) and a
  brand settings page at `/brands`. The new invite template also needs a native read-through.

- 27 Dec: console redesign (two rows of metrics, donuts that filter the list, tabs, collapsible panels,
  plain timeline wording) and quick-reply buttons in the chat (`agent/quick_replies.py`). Sent messages
  keep their place in the chat (`frontend/src/messageOrder.ts`).
- After a side question at the read-back ("give me a discount") the agent now repeats the read-back, so
  a "yes" can only confirm that outcome.

## API review fixes (Sun 27 Dec)

- `.env.example`: comments moved onto their own lines; `config.py` now also ignores a trailing ` # comment`.
  Before, `cp .env.example .env` put the comment text into `FRONTEND_ORIGIN` and CORS refused localhost.
- Metrics: `superseded` conversations are left out of `total`, `contacted` and `by_reason` (they stay in `by_outcome`).
- `POST /api/ops/simulate-ndr`: at most 10 per rolling minute for the whole process, then 429.
- No `DATABASE_URL`: database endpoints answer 503 with a clear `detail` instead of crashing.
- An unexpected error answers a JSON 500 that keeps its CORS headers (`CatchServerErrors` in `main.py`,
  placed inside the CORS middleware). Only the error type, path and code line are logged.
- Input limits: the eval message hook has the 2,000-character limit (422); NUL characters are removed from
  messages and search filters; `last_message` in a summary is the first 200 characters.

## Next steps, in order

0. Fix the parser misreads in `agent/rules.py` (run `eval/run_regression.py` for the list), with tests.
1. Deploy (phase 4). Needs from the owner: a Render account connected to the GitHub repo. `render.yaml` is a blueprint for both services (untested). Region Ohio, next
   to Neon. Env vars to set on Render: `DATABASE_URL`, `TMS_API_KEY`, `GOOGLE_API_KEY`, `FRONTEND_ORIGIN`,
   `EVAL_HOOKS_ENABLED=true` (without it the graders' hooks return 404; the blueprint sets it, a service
   created by hand does not), and `VITE_API_BASE` on the static site. The API logs a `configuration:`
   warning at start-up if `DATABASE_URL`, `EVAL_HOOKS_ENABLED` or `TMS_API_KEY` is missing: read the first
   log lines after the deploy. Add an uptime pinger on `/health`.
2. After deploy:
   - Register the webhook: `POST /v1/webhooks {"url": "https://<api>/api/webhook/ndr?token=<WEBHOOK_SECRET>"}`, create a test NDR,
     and read the logs for "ndr webhook received, top-level keys" to learn the real payload shape.
   - Play all nine outcomes in four languages through the two eval hooks on the live URL.
   - Put the live URL in the README.
3. Test a Sunday re-attempt against the real TMS and record the error code in `docs/tms-notes.md`.
4. Walkthrough practice with `docs/walkthrough-notes.md`.

## Open risks

- Shipments, timeline events and `tms_writes` are keyed by the AWB alone. If two TMS keys really share an
  AWB string, the console detail mixes their rows. Writes still go to the right tenant. `docs/tms-notes.md`
  suggests AWBs are derived from the tenant id, but that is not proven.
- The poller skips an AWB that already has a conversation under any TMS key.
- Two start calls at the same moment for one AWB can still leave two conversations (no unique index).
- An opted-out shipment still gets an opening if started again.
- Locally every request is slow (3 to 8 s reads, up to 26 s for a confirming yes) because Neon is far away.

## Running tests fast

Port 5432 on this machine belongs to a Windows Postgres, so `docker compose up` cannot be reached on it.
Use a container on another port and point the tests at it:

```
docker run -d --name dellivery-test-pg -e POSTGRES_USER=dellivery -e POSTGRES_PASSWORD=dellivery -e POSTGRES_DB=dellivery -p 55432:5432 postgres:16
$env:DATABASE_URL='postgresql+asyncpg://dellivery:dellivery@localhost:55432/dellivery'
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m pytest -q
```

## Decisions made (full table in docs/plan.md)

1. Channel: web chat opened from a link. 2. LLM: direct Gemini call (`google-genai`), not ADK.
3. Sunday or out-of-range day: offer the nearest valid day, write only after a yes.
4. Address without a landmark: ask for it. 5. Ingest all 2,000 seeded NDRs.
6. Ops console open, phone numbers masked. 7. Bonus: pincode check and native-script replies; no voice call.
8. Local commits per task; GitHub remote to be added by the owner.

## Environment

- Windows, Git Bash. Python 3.12 venv at `backend/.venv`. Node 24.
- `.env` in the repo root (gitignored) holds `DATABASE_URL` (Neon, us-east-2), `TMS_API_KEY` (a sandbox tenant), `GOOGLE_API_KEY`. `app/config.py` loads it; do not `source` it in a shell (the URL contains `&`).
- Neon: the URL is converted for asyncpg in `app/db.py`. Migrations and tests use the direct host
  (the `-pooler` part of the hostname is removed); the app uses the pooled one.
- Docker is installed but was not running; everything uses Neon.
- LLM model: `gemini-3.5-flash-lite` (default in `app/agent/llm.py`; `LLM_MODEL` in `.env` is empty).
- Set `PYTHONIOENCODING=utf-8` when a script prints Hindi or Tamil.

## What has not been verified

- Anything about the deploy and `render.yaml`. The eval hooks on a live URL.
- Full Hindi and Tamil conversations in the running app, a not-serviceable pincode, the LLM fallback result.
- The layout on a phone. The Hindi and Tamil templates have not had a native read-through.

## Known gaps to state in the README

- The chat link is not sent automatically: that needs an SMS or WhatsApp business account.
- Console has no login (decision 6). Consequence, stated in the README: the console API lists conversation
  ids, so anyone who can reach it can post as a customer and cause a real TMS write. Not changed, because the
  graders must use the console without credentials.
- The webhook is protected by a secret in its address (`WEBHOOK_SECRET`) and 10 lookups a minute; the TMS signs nothing.
- One conversation per AWB is guaranteed only within one process (no unique index). Fine on one Render instance.
- PII and the LLM: known values, phones, emails and numbers of 5+ digits are masked, and messages with
  address words are never sent. A bare locality name with no address word could still reach the LLM.
- Brand config: allowed actions and languages are enforced; tone only changes the greeting name. Opening and
  clarify messages still list options a brand has switched off. Reminders ignore tone.
- "Rescued" means an outcome was booked; actual delivery success is not visible in the sandbox.
- Today's slots are not checked against the clock ("today morning" asked at 6 pm is accepted, as the TMS does).
- 2 of 84 Hinglish sample conversations get a reply in another language: both are a single bare "STOP" with no language signal.
- TMS unknowns: Sunday error code, webhook payload, idempotency key lifetime, what a lost response looks like.
- The probe left a junk webhook URL (`not-a-url`) registered on the sandbox tenant.

## Map of the code

- `backend/app/tms/`: `limiter.py` (25 per rolling minute), `client.py` (retries, 429, pagination),
  `writeback.py` (outbox, idempotency key, read-back verification).
- `backend/app/agent/`: `rules.py` (parser), `dates.py`, `language.py`, `templates.py` (all customer text),
  `machine.py` (the only place that decides replies and writes), `llm.py` (fallback), `outcome.py` (`Parsed`).
- `backend/app/safety/`: `guard.py` (promise words), `pii.py` (masking).
- `backend/app/api/`: `eval.py` (grader hooks, fixed contract), `chat.py`, `ops.py`, `webhook.py`.
- `backend/app/jobs.py` (poller, reminder, hand-over, scheduler), `events.py` (pub/sub for SSE),
  `models.py`, `db.py`, `config.py`, `main.py`.
- `frontend/src/`: `pages/CustomerChat.tsx`, `pages/OpsConsole.tsx`, `pages/BrandSettings.tsx`, `api.ts`, `mock.ts` (mock mode).
- `eval/run_samples.py`: the 300-sample harness. `eval/run_regression.py`: our own conversations and failure scenarios.

## Working rules agreed with the owner

- The owner must be able to explain every line: plain, readable Python, comments that say why.
- One task, its tests, one commit. Never commit secrets. British spelling in docs and comments.
- No new dependency without asking. Never log or send to the LLM a real name, phone or address.
- The owner wants parallel execution with subagents. Give each agent its own files, tell it not to commit,
  and review and commit its work yourself.

## Code review of Sun 27 Dec

Five reviewers covered the whole application; every finding was fixed or is listed here.

- State machine: only a strict yes decided by code writes. A hedge ("ok wait"), a refusal that starts with
  a yes-word, or a yes from the LLM repeats the read-back. Some true yeses with extra words are asked again.
- Parser: false opt-outs on "bus stop", negated yeses, re-attempts read as returns, "phone pe", the wrong
  day when two days are named, slow regexes (only the first 500 characters are parsed).
- Safety: the promise guard reads look-alike and spread-out spellings; names, numbers and instruction-like
  text are kept from the model; the model can no longer answer "confirm"; a customer name or brand that is a
  link or a promise is left out of our messages.
- TMS and jobs: a write interrupted by a restart is handed to ops after five minutes; one shared HTTP
  client; the webhook checks our database before the TMS; the poller pauses between pages.
- API and frontend: see the commits of that day.

Left open on purpose: the guard is vocabulary only, so "We cannot give a discount" is blocked too; a single
unknown name with no title or family word can still reach the model; "I want my money" starts a re-attempt
question; the console API has no login.
