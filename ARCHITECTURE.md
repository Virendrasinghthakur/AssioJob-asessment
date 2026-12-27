# Architecture

How the Dellivery NDR agent is built, and why. Setup and test commands are in the [README](README.md).

## The whole system

```mermaid
flowchart LR
    TMS[(TMS sandbox)]
    subgraph Vercel
        UI[React app<br/>ops console and customer chat]
    end
    subgraph Render [Render: one FastAPI process]
        IN[jobs.py poller<br/>webhook.py]
        API[chat, ops and eval APIs]
        AGENT[agent/machine.py<br/>state machine]
        WB[tms/writeback.py<br/>outbox]
        CL[tms/client.py<br/>retries, rate limit]
    end
    DB[(Neon Postgres)]
    LLM[Gemini<br/>fallback only]

    TMS -- failed deliveries --> IN --> AGENT
    UI <--> API --> AGENT
    AGENT -. masked text .-> LLM
    AGENT --> WB --> CL --> TMS
    AGENT <--> DB
    WB <--> DB
```

Vercel serves the pages and forwards `/api/...` to Render. The pages themselves call Render directly, so live updates
(server-sent events) do not pass through a proxy.

## The life of one failed delivery

1. **In.** The poller reads open NDRs page by page, or the webhook reports one. Both use `ingest_ndr`, so a shipment gets
   one chat.
2. **Open.** The first message depends on the failure reason and the customer's language.
3. **Understand.** `rules.py` reads each reply. Gemini is asked only when the rules cannot decide, and only sees masked text.
4. **Agree.** The state machine collects what is missing, checks the pincode and the date, and reads the result back.
5. **Write.** Only after a yes that code has recognised. STOP is the exception: it is carried out at once.
6. **Show.** Every step is a row in `timeline_events`, and the console updates live.
7. **Silence.** One reminder after 30 minutes. After another 30, the desk takes over.

States: `opened → collecting → awaiting_confirmation → writing → closed`, plus `handed_to_ops` and `opted_out`.

## Decisions that matter

| Decision | Why |
|---|---|
| Rules first, LLM as fallback | A wrong intent can become a wrong booking. Rules can be tested and cost nothing |
| The LLM never writes to the TMS or to a customer | It returns a small JSON structure. Code checks it, and all customer text comes from `templates.py` |
| A `pending` row is saved before each TMS write | After a crash we know what was in progress |
| Same idempotency key on every retry | The TMS sometimes applies a write and loses the answer. A retry must not book twice |
| Read the shipment when the answer is lost | We tell the customer "done" only when the TMS shows it |
| At most 25 requests a minute per key | The TMS allows 30 and counts failed requests too |
| One process | Locks, live updates and the scheduler stay simple. More traffic would need a queue and Redis |

## Data

| Table | Holds |
|---|---|
| `shipments` | AWB, reason, brand, customer details |
| `conversations` | state, language, outcome, takeover, opt-out |
| `messages` | who said what, and when |
| `timeline_events` | every event of a shipment, with personal data masked |
| `tms_writes` | the outbox: action, payload, unique idempotency key, status |
| `brand_config` | tone, allowed actions and languages for each brand |

## When something fails

| Failure | What happens |
|---|---|
| TMS answers 500 or times out | Up to 5 tries with growing waits |
| TMS answers 429 | Wait as long as it asks, then try again |
| TMS stays down | The desk gets the chat; the customer is never told "done" |
| Restart in the middle of a write | A job reads the shipment, then finishes the chat or hands it over |
| STOP while the TMS is down | Saved on our side first, sent to the TMS later |
| Gemini fails or is slow | The agent asks a clarifying question |

## Safety

- Names, phones, addresses and pincodes are masked before any LLM call and in logs.
- `guard.py` checks every outgoing message for promises of refunds, discounts or free delivery.
- STOP is checked before anything else, in all four languages, even while a person has taken over.
- The console has no login, so that the graders can use it. It must not hold real customer data until it has one.

## What would change for production

A login with roles, signed chat links, automatic sending through WhatsApp Business, a job queue, several servers, and
delivery results from the TMS, to measure real rescues instead of agreed ones.
