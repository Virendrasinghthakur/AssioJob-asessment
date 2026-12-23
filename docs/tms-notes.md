# TMS notes

What the sandbox actually does, found by probing it on 23 Dec 2026 (IST).
The API key is in `.env` only and is never written here.

## Tenant

`POST /v1/sandbox/tenants` with `{"name": "..."}` returns **201**:

```json
{"tenant_id": "tb8706763", "api_key": "<in .env>", "ndr_events": 2000}
```

## Errors

Every error has the same shape:

```json
{"error": {"code": "BAD_DATE", "message": "date must be between 2026-12-23 and 2026-12-26"}}
```

| HTTP | code | When |
|---|---|---|
| 401 | `UNAUTHORIZED` | missing or wrong key |
| 404 | `NOT_FOUND` | unknown AWB ("No such shipment") or unknown path ("No such route") |
| 409 | `OPTED_OUT` | any write on a shipment that has opted out |
| 422 | `BAD_DATE` | reattempt date missing, wrong format, in the past, or beyond today + 3 |
| 422 | `BAD_SLOT` | slot missing or not morning / afternoon / evening |
| 422 | `BAD_PINCODE` | address pincode is not 6 digits |
| 422 | `NOT_SERVICEABLE` | address pincode is 6 digits but not delivered to |
| 422 | `BAD_ADDRESS` | `line1` missing |
| 422 | `BAD_MODE` | payment mode missing or not `prepaid` |
| 429 | `RATE_LIMITED` | over 30 requests per minute |
| 500 | `INTERNAL` | random ("Upstream timeout"); retry |

## Rate limit and random failures

- Requests 1 to 30 in a burst passed; request 31 got 429 with `Retry-After: 53` (seconds, an integer).
  This looks like a fixed one-minute window, not a sliding one.
- There are no `X-RateLimit-*` headers. We must count ourselves.
- A request that fails with 500 still counts towards the 30.
- Random 500s are rare: 1 in about 110 calls so far.
- Not yet seen: a write whose response is lost. The brief says it happens.

## GET /v1/ndr

```json
{
  "data": [
    {
      "ndr_id": "NDRB87000001",
      "awb": "DLVB870100000",
      "brand": "Wakefit",
      "reason_code": "CUSTOMER_NOT_REACHABLE",
      "courier_remark": "Phone switched off, no answer at door",
      "attempt_no": 2,
      "attempted_at": "2026-12-19T17:52:16.742Z",
      "payment_mode": "COD",
      "cod_amount": 399,
      "customer": {"name": "...", "phone": "...", "preferred_language": null},
      "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
      "items": [{"sku": "SKU8413", "name": "Kurta", "qty": 1}]
    }
  ],
  "page": 1, "per_page": 50, "total": 2000, "next_page": 2
}
```

- `per_page` is capped at 50 (asking for 1000 gives 50). `per_page=0` becomes 1. `page=0` becomes 1.
- A page past the end returns 200 with empty `data` and `next_page: null`.
- `status=closed` returned 0 rows on a fresh tenant. An unknown status returns 200 with no rows, not an error.
- `awb=<awb>` returns one row, and that row has an extra `"status": "open" | "closed"` field.
  Rows in the plain list did not show `status` in what we looked at; treat it as optional.
- An NDR becomes `closed` after a successful reattempt write.
- `preferred_language` is `null` when unknown. The address has no `landmark` until one is written.
- Timestamps are UTC (`Z`). Convert to IST ourselves.

## GET /v1/shipments/{awb}

```json
{
  "awb": "DLVB870100000", "brand": "Wakefit", "status": "NDR",
  "payment_mode": "COD", "cod_amount": 399,
  "address": {"line1": "108, Civil Lines", "city": "Mumbai", "pincode": "400013"},
  "next_attempt": null, "opted_out": false,
  "timeline": [{"at": "2026-12-19T17:52:16.742Z", "event": "DELIVERY_FAILED", "detail": "CUSTOMER_NOT_REACHABLE"}]
}
```

- No customer name or phone here. Those come only from `/v1/ndr`.
- `status` values seen: `NDR`, `REATTEMPT_SCHEDULED`, `RTO_CONFIRMED`.
- `payment_link` appears only after a switch to prepaid.
- Unknown AWB: 404 `NOT_FOUND`.

## GET /v1/pincodes/{pincode}

```json
{"pincode": "400013", "valid": true, "serviceable": true}
```

- `999999`: `valid: true, serviceable: false`.
- `12345` (5 digits): 200 with `valid: false, serviceable: false`.
- Letters (`abcdef`): 404 "No such route". Check the format ourselves before calling.
- `411001` (Pune) was rejected by the address write as not serviceable, so real pincodes can fail too.

## Writes

Every successful write returns **200** with the same shape:

```json
{
  "awb": "...", "status": "REATTEMPT_SCHEDULED",
  "next_attempt": {"date": "2026-12-24", "slot": "morning"},
  "address": {"line1": "...", "city": "...", "pincode": "..."},
  "payment_mode": "COD", "payment_link": null, "opted_out": false
}
```

| Write | Effect on the shipment | Timeline event (detail) |
|---|---|---|
| `/reattempt` | `status: REATTEMPT_SCHEDULED`, `next_attempt` set | `REATTEMPT_SCHEDULED` ("2026-12-24 morning: note") |
| `/address` | `address` replaced, status unchanged | `ADDRESS_UPDATED` ("12 MG Road, 400013") |
| `/payment-mode` | `payment_mode: PREPAID_PENDING`, `payment_link` set | `PAYMENT_LINK_SENT` (the link) |
| `/rto` | `status: RTO_CONFIRMED` | `RTO_CONFIRMED` (the reason) |
| `/opt-out` | `opted_out: true`, status unchanged | `CUSTOMER_OPTED_OUT` |

### Reattempt

- Accepted dates: today to today + 3, in IST. Today is accepted.
- The date check runs before the slot check.
- **Sunday not tested yet.** On 23 Dec the nearest Sunday (27 Dec) is 4 days ahead, so it fails the range
  check anyway. Re-test on Thu 24 Dec or later, when Sunday falls inside the window.
- `note` is optional and shows up in the timeline detail.

### Address

- Only `line1` and `pincode` are required by the TMS. `landmark` and `city` are optional;
  a missing `landmark` is stored as `null` and a missing `city` keeps the old city.
  Our own rule (always collect a landmark) is stricter than the TMS.
- The TMS checks the pincode itself (`BAD_PINCODE`, `NOT_SERVICEABLE`).
  We still call `/v1/pincodes` first so we can ask the customer again before writing.

### Payment mode

- The response carries `payment_link` (`https://pay.dellivery.example/<awb>`). We can show it to the customer.

### RTO

- `reason` is optional (an empty body works). We always send one.
- **RTO is not final.** A reattempt write after an RTO succeeded and changed the status back to
  `REATTEMPT_SCHEDULED`. Our state machine must stop further writes once a conversation is closed.

### Opt-out

- After opt-out, other writes return 409 `OPTED_OUT`. Repeating opt-out returns 200.

## Idempotency

- With the same `Idempotency-Key`, the second call returns the first response again, adds the header
  `Idempotent-Replay: true`, and adds no timeline event.
- The key alone decides. The same key with a different payload replays the old response and
  **silently ignores the new payload**. So the key must include the payload hash, as planned.
- Without a key nothing is deduped: every write that changes something adds a timeline event,
  including repeated RTO, opt-out and payment-mode calls.
- How long a key is remembered: not tested yet (needs a wait of hours).

## Sandbox NDR

`POST /v1/sandbox/ndr` returns **201** with one NDR object (same shape as a `/v1/ndr` row).

- All fields are optional. Defaults: `CUSTOMER_NOT_REACHABLE`, language `null`, a fixed customer and address.
- Nothing is validated: `reason_code: "BOGUS"` and `language: "xx"` are accepted as given.
- Test AWBs start with `DLVS`; the 2,000 seeded ones start with `DLVB`.

## Webhooks

- `POST /v1/webhooks` returns 200 and echoes the body. The URL is not validated (`{}` and `"not-a-url"` both pass).
- `GET /v1/webhooks` does not exist (404).
- **Payload of `ndr.created` is still unknown.** We need a public URL to receive it; capture it after the first deploy.
- The probe left `not-a-url` registered on this tenant. Register the real URL after deploy and check
  whether it replaces the old one or adds to it.

## Still open

1. Sunday reattempt error (test from 24 Dec).
2. `ndr.created` webhook payload, and whether a second registration replaces the first.
3. How long an idempotency key lives.
4. What a "lost response" looks like (timeout, dropped connection or 5xx).
