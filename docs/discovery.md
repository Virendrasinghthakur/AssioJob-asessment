# Discovery note: Dellivery NDR rescue pilot

## The problem

About 18% of Dellivery's cash-on-delivery shipments fail on the first attempt. Each failure is an NDR
(non-delivery report). A 40-person desk in Gurugram calls customers from a spreadsheet and reaches about
35% of them, usually after the courier has already marked the parcel for return. Every return to origin
(RTO) costs the brand ₹150 to ₹200, and brands are leaving over RTO rates.

## Users

| User | What they need |
|---|---|
| Customer | A quick way to fix the delivery, in their own language, without a phone call |
| NDR desk agent (Fatima's team) | See every conversation, take over the hard ones, stop making routine calls |
| Ops head (Ritu) | Rescued count, RTO trend, and cost per rescued shipment for finance |
| TMS team (Karan) | A client that respects the rate limit and never double-books a courier |
| Brand | Fewer RTOs, and no promises made in its name |

## Today's process

1. The courier marks a failed attempt in the TMS.
2. The NDR appears in a spreadsheet for the desk.
3. An agent phones the customer, often hours later, and reaches about one in three.
4. The agent types the fix into the TMS by hand.
5. Unreached shipments go to RTO.

The weak points are speed (hours, not minutes), reach (35%), and manual write-back, which once caused a
double reschedule when a vendor retried a write.

## What we are building

An agent that reads NDR events from the TMS, messages the customer on a web chat within minutes, collects
one of four fixes, reads it back, and writes it to the TMS only after the customer says yes.

| Failure reason | Opening question | Likely outcome |
|---|---|---|
| Customer not reachable | Which day and slot suit you? | Re-attempt |
| Address issue | House number, landmark, pincode? | Address update |
| Future delivery requested | Which day and slot? | Re-attempt |
| Customer refused | Deliver again, or return? | Re-attempt or RTO |
| COD not ready | Another day, or pay online? | Re-attempt or prepaid |

## Success metrics

| Metric | Today | Pilot target (4 weeks) | How we measure it |
|---|---|---|---|
| RTO rate on pilot brands | 31% | Below 24% | TMS shipment status |
| Re-attempt success | Not tracked | Above 70% | Delivered after an agent-booked re-attempt |
| Time to first contact | Hours | Under 30 minutes | NDR time to first agent message |
| Median time to resolve | Not tracked | Under 2 hours | Conversation opened to outcome written |
| Cost per rescued shipment | Desk salary | Under ₹10 | Channel and LLM cost divided by rescued shipments |
| Wrong or duplicate writes | At least one last quarter | Zero | TMS timeline against our write log |

"Rescued" means a re-attempt booked, an address corrected, or a switch to prepaid. The console can only
show booked outcomes; whether the parcel was then delivered needs the TMS delivery status, which the
sandbox does not provide.

## Scope

**In scope**
- NDR intake by polling, with the webhook as a speed-up. Karan said the webhook drops events.
- Conversations in English, Hinglish, Hindi and Tamil.
- Four write-backs: re-attempt, address, payment mode, RTO. Opt-out on STOP.
- One reminder after 30 minutes of silence, then hand-over to the desk after 60.
- An ops console: live list, filters, takeover, shipment timeline, metrics.
- Per-brand settings for allowed actions and languages.

**Not in scope for the pilot**
- WhatsApp itself. The pilot uses a web chat opened from a link; the channel sits behind one small
  interface so WhatsApp can replace it once Dellivery has an approved business account.
- Outbound voice calls for customers who never reply.
- Payment collection. The TMS issues the payment link; we only pass it on.
- Console login and roles. The pilot console is open and masks phone numbers.
- Languages beyond the four above.

## Key design choices

- **Rules first, LLM second.** A rule-based parser reads each message. An LLM is asked only when the rules
  cannot decide, and it may only return a fixed structure. It never writes text to the customer and never
  triggers a write. This keeps cost near zero and behaviour explainable.
- **Templates only.** Every customer-facing sentence is a reviewed template, so the agent cannot promise a
  refund or discount. A guard checks every outgoing message as a second line of defence.
- **Exactly-once writes.** Each outcome has a deterministic idempotency key and an outbox row saved before
  the TMS call. If the response is lost, we read the shipment back before deciding what happened.
- **Confirm before writing.** Nothing is written without a yes, except opt-out.

## Risks

| Risk | Effect | Mitigation |
|---|---|---|
| Wrong reschedule | Courier penalised, trust lost | Read-back and yes before any write; dates validated in IST; full timeline per shipment |
| Duplicate write after a lost response | Double booking | Idempotency key, outbox, read-back verification |
| TMS down or rate limited | Customers left waiting | Retries with backoff, 25 requests per minute per key, hand-over to the desk if a write cannot be confirmed |
| Message misunderstood | Wrong outcome or annoyed customer | Clarifying question instead of a guess; three misses hand over to a person |
| PII reaching a third-party LLM | Legal breach | Names, phones, addresses and pincodes masked before any LLM call or log line; a test enforces it |
| A promise made in the brand's name | Brand bills Dellivery | Templates only, promise guard on agent and desk messages |
| Customers do not open a web link | Low reach | Measure open rate in week 1; move to WhatsApp if it is low |
| Hindi and Tamil wording reads unnaturally | Lower reply rate | Native review of templates before go-live |

## Week 1 of a real rollout: what we would measure

- Reach: share of NDR customers who open the chat and who reply, by language and by reason.
- Share of conversations resolved without a human, and why the rest were handed over.
- Share of messages the rules could not parse, to grow the vocabulary.
- Every write compared with the TMS timeline, to prove zero duplicates.
- Delivery success of agent-booked re-attempts against desk-booked ones.
