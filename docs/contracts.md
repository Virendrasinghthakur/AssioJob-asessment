# Internal interfaces

Each module is small and has one job. These are the function signatures the modules
agree on, so they can be built and tested separately.

## agent/outcome.py (exists)

`Parsed(intent, day_offset, slot, line1, landmark, pincode)` dataclass, plus `INTENTS` and `SLOTS`.

## agent/dates.py

```python
IST                                         # zoneinfo.ZoneInfo("Asia/Kolkata")
MAX_DAYS_AHEAD = 3
def today_ist(now: datetime | None = None) -> date
def is_valid_reattempt_date(day: date, today: date) -> bool   # today..today+3, not Sunday
def next_valid_date(day: date, today: date) -> date | None    # first valid day on or after `day` (clamped to today); None if none in the window
def date_for_offset(offset: int, today: date) -> date
```

## agent/language.py

```python
def detect(text: str, hint: str | None = None) -> str    # "en" | "hinglish" | "hi" | "ta"
```
Devanagari script gives `hi`, Tamil script gives `ta`, Roman text is `hinglish` or `en`.
`hint` (the previous language or the TMS preferred_language) is returned only when the
text has no usable signal (digits, emoji, "ok", a bare pincode).

## agent/rules.py

```python
def is_stop(text: str) -> bool                            # STOP in any case, with surrounding spaces / punctuation
def parse(text: str, today: date) -> Parsed               # never raises; intent "unclear" if it cannot decide
```
- Works on all four languages without being told which one.
- A message can carry several things: "parso subah" gives reattempt + day_offset 2 + slot morning;
  "tomorrow" alone gives reattempt + day_offset 1 + slot None.
- Weekday names ("Monday", "somvar", "திங்கள்") become a day_offset from `today`.
- A bare number of 4 to 7 digits is treated as a pincode attempt: intent address_update, pincode as typed.
- Priority when several match: opt_out, abuse, promise_request, rto, prepaid, address_update, reattempt, confirm/deny, off_topic, unclear.

## agent/templates.py

```python
def render(key: str, language: str, **values) -> str      # KeyError for an unknown key
def day_label(day: date, today: date, language: str) -> str    # "tomorrow (Thu 24 Dec)" in the language
def slot_label(slot: str, language: str) -> str
TEMPLATE_KEYS: tuple[str, ...]
```
Every key has all four languages (`en`, `hinglish` in Roman script, `hi` in Devanagari, `ta` in Tamil script).
Keys and their `{placeholders}`:

| Key | Placeholders | Purpose |
|---|---|---|
| `chat_invite` | brand, link | Sent by the desk outside our chat: carries the chat link. No customer name. |
| `opening_CUSTOMER_NOT_REACHABLE` | name, brand | First message, per reason code. Says who we are, what happened, asks what they need. |
| `opening_ADDRESS_ISSUE` | name, brand | asks for house number, landmark, pincode |
| `opening_FUTURE_DELIVERY_REQUESTED` | name, brand | asks which day and slot |
| `opening_CUSTOMER_REFUSED` | name, brand | asks: deliver again or return? |
| `opening_COD_NOT_READY` | name, brand, amount | offers re-attempt or paying online |
| `ask_day_and_slot` | | which day (next 3 days, not Sunday) and morning / afternoon / evening |
| `ask_day` | slot | have the slot, need the day |
| `ask_slot` | day | have the day, need the slot |
| `offer_next_valid_day` | day, slot | asked-for day not possible (Sunday or too far); offer this one; yes/no |
| `no_valid_day` | | no valid day could be worked out; ask again |
| `ask_address` | | need house number + street, landmark, 6-digit pincode |
| `ask_line1` | | have the rest, need house number and street |
| `ask_landmark` | | need a landmark |
| `ask_pincode` | | need the 6-digit pincode |
| `pincode_invalid` | pincode | not 6 digits; ask again |
| `pincode_not_serviceable` | pincode | we do not deliver there; ask for another |
| `confirm_reattempt` | day, slot | read back; yes/no |
| `confirm_address` | line1, landmark, pincode | read back; yes/no |
| `confirm_address_no_landmark` | line1, pincode | read back when the customer has no landmark; yes/no |
| `confirm_prepaid` | amount | read back; yes/no |
| `confirm_rto` | | read back: cancel and return to seller; yes/no |
| `done_reattempt` | day, slot | written; goodbye |
| `done_address` | | written; goodbye |
| `done_prepaid` | link | written; here is the payment link |
| `done_prepaid_no_link` | contact | written, but the TMS returned no payment link: gives our contact instead |
| `done_rto` | | written; goodbye |
| `denied` | | customer said no at confirmation; ask what they would like instead |
| `opt_out_confirmed` | | one final message: no more messages |
| `close_politely` | contact | abuse: no argument, give the ops contact, close |
| `redirect` | | off-topic: steer back to the delivery, restate the options |
| `no_promise` | | cannot change price or terms; offer re-attempt or return. Must NOT contain any promise word (see guard) |
| `clarify` | | did not understand; list what we can do |
| `action_not_available` | | the brand does not allow the action the customer asked for (brand_config); names no alternatives |
| `reminder` | name, brand | the one reminder after silence |
| `handed_to_ops` | | a team member will take over |
| `write_failed` | | could not update right now; our team will follow up |

## safety/guard.py

```python
def violates(text: str) -> bool            # True if text mentions refund / discount / cashback / free delivery / money back / "you don't have to pay" in any of the 4 languages
def check_outgoing(text: str) -> str       # returns text if clean, raises PromiseViolation otherwise
```
No template may trip the guard. There is a test that renders every template in every language through it.

## safety/pii.py

```python
def mask_text(text: str, known: dict | None = None) -> tuple[str, dict]
    # known = {"name": "...", "phone": "...", "line1": "...", "landmark": "...", "pincode": "..."}
    # Replaces known values, any 10-digit phone and any 6-digit pincode with [NAME], [PHONE], [ADDRESS], [LANDMARK], [PINCODE_1] ...
    # Returns the masked text and the map placeholder -> real value.
def unmask(text: str, mapping: dict) -> str
def mask_phone(phone: str) -> str          # "9000000000" -> "******0000" (for the ops console)
def safe_detail(detail: dict) -> dict      # copy of a timeline detail dict with PII keys masked
```

## tms/writeback.py

```python
@dataclass
class WriteResult:
    ok: bool
    response: dict | None      # the TMS write response (has payment_link, next_attempt ...)
    error_code: str | None     # TMS code such as BAD_DATE, NOT_SERVICEABLE, OPTED_OUT, or "UNAVAILABLE"

def idempotency_key(awb: str, action: str, payload: dict, scope: str) -> str     # sha256 hex of awb|action|canonical JSON|scope
def change_is_applied(action: str, payload: dict, shipment: dict) -> bool   # compare a GET /shipments body with what we wanted
async def execute_write(session: AsyncSession, client: TMSClient, awb: str, action: str, payload: dict, scope: str) -> WriteResult
```
`action` is the TMS path segment: `reattempt`, `address`, `payment-mode`, `rto`, `opt-out`.
`scope` is the id of the conversation that confirmed the outcome: one outcome of one conversation is written once.

Steps in `execute_write`:
1. Build the key. If a `tms_writes` row with that key is `done`, return its stored response without calling the TMS.
2. Otherwise insert (or reuse) the row as `pending` and commit, before calling the TMS.
3. `client.write(...)` with the key. The client already retries with the same key.
4. `TMSError` (4xx): mark `failed` with the code. `TMSUnavailable`: GET the shipment; if `change_is_applied`, mark `done`; else mark `failed` with `UNAVAILABLE`.
5. Add a `timeline_events` row (`tms_write_done` or `tms_write_failed`, detail masked) and commit.

## HTTP API for the frontend

All JSON. Times are ISO 8601 UTC. `Message` = `{id, sender, text, created_at}` with sender `agent | customer | ops`.

`ConversationSummary` = `{id, awb, brand, reason_code, state, outcome, language, human_takeover, opted_out,
customer_name, customer_phone_masked, city, last_message, last_message_at, created_at, resolved_at}`

### Customer chat

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/chat/{conversation_id}` | | `{conversation_id, state, language, brand, messages: Message[], quick_replies: string[]}` |
| POST | `/api/chat/{conversation_id}/messages` | `{text}` | `{messages: Message[], state, quick_replies: string[]}` (the new agent replies; the buttons that fit the last question) |
| GET | `/api/chat/{conversation_id}/events` | | SSE; event `message`, data = one `Message` |

### Ops console

| Method | Path | Body / query | Response |
|---|---|---|---|
| GET | `/api/ops/conversations` | `state, reason_code, language, brand, q, view (needs_person, in_progress, rescued), outcome, page (from 1), per_page (1 to 100, default 25)` | `{data: ConversationSummary[], total, page, per_page}` |
| GET | `/api/ops/conversations/{id}` | | `{conversation: ConversationSummary, shipment, messages: Message[], timeline, tms_writes}` |
| POST | `/api/ops/conversations/{id}/takeover` | | `ConversationSummary` (human_takeover true; the agent stops replying; 409 if opted out) |
| POST | `/api/ops/conversations/{id}/release` | | `ConversationSummary` (changes only the flag: in state `handed_to_ops` the agent stays silent) |
| POST | `/api/ops/conversations/{id}/resolve` | `{outcome, note?}` | `ConversationSummary` (closed; see "The desk ends a chat" below) |
| POST | `/api/ops/conversations/{id}/messages` | `{text}` | `Message` (sender `ops`; 409 if nobody has taken over or the customer opted out, 422 if the promise guard refuses the text) |
| POST | `/api/ops/conversations/{id}/invite` | | `{text, link}` (prepares the invite, does not send it; 409 if closed or opted out) |
| GET | `/api/ops/brands` | | `{data: string[]}` (every brand with a shipment) |
| GET | `/api/ops/brand-config` | | `{data: BrandConfig[]}` (saved settings only) |
| PUT | `/api/ops/brand-config/{brand}` | `{tone, allowed_actions, languages}` | `BrandConfig` = `{brand, tone, allowed_actions, languages}` (`allowed_actions` and `languages` need at least one known value each, else 422) |
| GET | `/api/ops/metrics` | | see below |
| GET | `/api/ops/events` | | SSE; event `conversation`, data = `{id}` whenever a conversation changes |
| POST | `/api/ops/simulate-ndr` | `{reason_code, language}` | `{conversation_id, awb}` (creates a sandbox NDR and opens a conversation; at most 10 per rolling minute for the whole server, then 429; 502 if the TMS refuses, 503 if it cannot be reached or no TMS key is set) |

- `shipment` = `{awb, brand, reason_code, payment_mode, cod_amount, address_line1, landmark, city, pincode, customer_name, customer_phone_masked}`
- `timeline` = `[{id, type, detail, created_at}]`; `tms_writes` = `[{id, action, status, payload, attempts, error_code, updated_at}]`
- metrics = `{total, chats_opened, contacted, resolved, rescued, rescued_pct, handed_to_ops, opted_out,
  median_minutes_to_resolve, median_minutes_to_open, opened_within_30_min_pct,
  by_outcome: {outcome: count}, by_reason: {reason_code: count}, cost_per_rescued_inr}`. What they mean:
  - `chats_opened` = `total` = every conversation that was not superseded.
  - `contacted` = the customer wrote at least once, or the desk prepared an invite for this conversation
    (timeline event `chat_invite_prepared` with its `conversation_id`). Our opening message alone does not count.
  - `rescued_pct` = rescued conversations that were contacted / contacted, so it is never above 100; 0 when nobody
    was contacted. A chat the desk settled without any contact here counts in `rescued` only.
  - `median_minutes_to_open` and `opened_within_30_min_pct`: from the shipment's `attempted_at` (the courier's failed
    attempt, from the TMS) to the conversation's `created_at`. Only conversations that have both times and started
    after that attempt; null when there are none. They show how fast we opened the chat, not that the customer saw it.
  - `handed_to_ops` = needs a person now: state `handed_to_ops` or under takeover, and not opted out.
  - `cost_per_rescued_inr` = (contacted x channel fee + LLM calls x cost per call) / rescued; null without a rescue.
    LLM calls = timeline events `llm_fallback_used` and `llm_fallback_failed`.
- `last_message` in a `ConversationSummary` is a preview: the first 200 characters of the newest message. The full text is in `messages`.
- Metrics leave `superseded` conversations out of `total`, `contacted` and `by_reason`, so a shipment that was
  started twice counts once. They appear only in `by_outcome`.
- The desk ends a chat (`/resolve`): `outcome` is one of `reattempt, address_update, prepaid, rto, no_reply,
  close_politely`; `note` is optional, up to 500 characters. It RECORDS what the desk did and never writes to the TMS:
  the desk makes the change there first. Allowed only while a person has the chat (`human_takeover`, or state
  `handed_to_ops`). It sets state `closed`, the outcome and `resolved_at`, clears `pending` and `human_takeover`, and
  adds the timeline event `ops_resolved` with `{outcome}` plus the masked `note`, or `note_withheld: true` when the note
  may hold personal details we cannot mask. A rescue recorded by the desk counts as resolved and rescued like any other.
  409 if the customer opted out, the chat is closed or superseded, nobody has it, or a TMS write is in progress
  (state `writing`); 422 for another outcome or a note that is too long.
- Errors. Our own checks answer `{detail: "one sentence"}`:

  | Status | When |
  |---|---|
  | 400 | webhook only: the body is not a JSON object, or has no valid AWB |
  | 401 | webhook only: a secret is configured and it is missing or wrong |
  | 404 | no such conversation; on the eval start hook, no NDR for this AWB |
  | 409 | the action does not fit the conversation's state (opted out, closed, not taken over, being written) |
  | 422 | bad input: a message must be 1 to 2,000 characters (the eval message hook alone accepts an empty one), unknown reason, language, tone, action or outcome, an empty AWB or key on the eval start hook |
  | 429 | too many simulations, or too many messages in one customer chat in a minute (never for STOP or the eval hooks) |
  | 500 | `Something went wrong on the server`: anything unexpected (still with CORS headers) |
  | 502 | the TMS rejected the request (eval start hook, simulate) |
  | 503 | the database is not configured, or the TMS cannot be reached |

  A request of the wrong shape (missing field, wrong type, `per_page` out of range, unknown `view`) is refused by the
  framework before our code runs. That is also a 422, but its `detail` is a list: `[{loc, msg, type}, ...]`.
  NUL characters are removed from messages and filters.
- States: `opened, collecting, awaiting_confirmation, writing, closed, handed_to_ops, opted_out`.
- Outcomes: `reattempt, address_update, prepaid, rto, opt_out, close_politely, no_reply, superseded`. "Rescued" = reattempt, address_update or prepaid. `superseded` = closed because a newer conversation for the same AWB and TMS key replaced it; never resolved or rescued.
