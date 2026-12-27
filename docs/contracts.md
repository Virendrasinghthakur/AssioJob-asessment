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
def violates(text: str) -> bool            # True if text mentions refund / discount / cashback / free delivery / money back in any of the 4 languages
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
def mask_phone(phone: str) -> str          # "9167021521" -> "******1521" (for the ops console)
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
| GET | `/api/ops/conversations` | `state, reason_code, language, brand, q, view (needs_person, in_progress, rescued), outcome, page, per_page` | `{data: ConversationSummary[], total, page, per_page}` |
| GET | `/api/ops/conversations/{id}` | | `{conversation: ConversationSummary, shipment, messages: Message[], timeline, tms_writes}` |
| POST | `/api/ops/conversations/{id}/takeover` | | `ConversationSummary` (human_takeover true; the agent stops replying) |
| POST | `/api/ops/conversations/{id}/release` | | `ConversationSummary` |
| POST | `/api/ops/conversations/{id}/messages` | `{text}` | `Message` (sender `ops`; only allowed during takeover) |
| POST | `/api/ops/conversations/{id}/invite` | | `{text, link}` (prepares the invite, does not send it; 409 if closed or opted out) |
| GET | `/api/ops/brands` | | `{data: string[]}` (every brand with a shipment) |
| GET | `/api/ops/brand-config` | | `{data: BrandConfig[]}` (saved settings only) |
| PUT | `/api/ops/brand-config/{brand}` | `{tone, allowed_actions, languages}` | `BrandConfig` = `{brand, tone, allowed_actions, languages}` |
| GET | `/api/ops/metrics` | | see below |
| GET | `/api/ops/events` | | SSE; event `conversation`, data = `{id}` whenever a conversation changes |
| POST | `/api/ops/simulate-ndr` | `{reason_code, language}` | `{conversation_id, awb}` (creates a sandbox NDR and opens a conversation; at most 10 per rolling minute for the whole server, then 429) |

- `shipment` = `{awb, brand, reason_code, payment_mode, cod_amount, address_line1, landmark, city, pincode, customer_name, customer_phone_masked}`
- `timeline` = `[{id, type, detail, created_at}]`; `tms_writes` = `[{action, status, payload, attempts, error_code, updated_at}]`
- metrics = `{total, contacted, resolved, rescued, rescued_pct, handed_to_ops, opted_out, median_minutes_to_resolve,
  by_outcome: {outcome: count}, by_reason: {reason_code: count}, cost_per_rescued_inr}`
- `last_message` in a `ConversationSummary` is a preview: the first 200 characters of the newest message. The full text is in `messages`.
- Metrics leave `superseded` conversations out of `total`, `contacted` and `by_reason`, so a shipment that was
  started twice counts once. They appear only in `by_outcome`. `rescued_pct` = rescued / contacted.
- Errors: our own checks answer `{detail: "one sentence"}`. 422 for bad input (a message is 1 to 2,000 characters,
  also on the eval message hook, which alone accepts an empty text; NUL
  characters are removed from messages and filters), 429 for too many simulations, 503 when the database is not
  configured or the TMS cannot be reached, 500 `Something went wrong on the server` for anything unexpected
  (still with CORS headers).
- States: `opened, collecting, awaiting_confirmation, writing, closed, handed_to_ops, opted_out`.
- Outcomes: `reattempt, address_update, prepaid, rto, opt_out, close_politely, no_reply, superseded`. "Rescued" = reattempt, address_update or prepaid. `superseded` = closed because a newer conversation for the same AWB and TMS key replaced it; never resolved or rescued.
