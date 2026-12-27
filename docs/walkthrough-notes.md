# Walkthrough notes

Speaking notes for the 20-minute code walkthrough. The pilot pack does not describe the walkthrough
questions, so these cover the two we expect: a booking that went wrong, and what was cut.

## The system in five minutes

- **Problem.** 18% of cash-on-delivery parcels fail at the first attempt. The desk reaches 35% of those customers, and
  each return costs the brand ₹150 to ₹200.
- **Solution.** A chat in the customer's language agrees a fix, reads it back, and writes it to the TMS once. The desk
  sees everything and can step in.
- **Why rules and a state machine.** A wrong write costs money and trust. Rules are free, fast, testable and can be
  explained line by line. The price is vocabulary that must be grown by hand.
- **What the LLM does.** It only classifies a masked message the rules could not read. It cannot write to the
  TMS, confirm for the customer, or send its own words. Without it the agent asks a clarifying question.
- **How a yes protects the write.** Code, not the LLM, recognises the yes, and only at a read-back. STOP is the one
  write without a question.
- **How a write happens once.** An outbox row first, the same idempotency key on every try, and a look at the shipment
  when the answer is lost.
- **When things fail.** TMS down: the desk gets the chat and the customer is never told "done". Restart during a write:
  a job checks the TMS. STOP during an outage: saved on our side first, sent to the TMS later.
- **How it is evaluated.** The backend tests, the 300 samples, and our own conversations and failure scenarios, judged by
  what the TMS applied. The samples alone were not enough: they gave 100% while our own phrases found real misreads.

## If asked: why is there no login?

Authentication is intentionally off on the assessment console and API, because the evaluator needs unrestricted access.
This is a known trade-off for the assessment only. Anyone with the address can read names and addresses and can post
as a customer, which can cause a TMS write. So it must run on sandbox data, and it is not ready for real customers
until three things exist: a login with roles on `/api/ops/*`, signed and expiring chat links, and a separate address for
the customer chat.

## Week 1 of a real rollout: what we would measure

- Reach: share of NDR customers who open the chat and who reply, by language and by reason.
- Share of conversations resolved without a human, and why the rest were handed over.
- Share of messages the rules could not parse, to grow the vocabulary.
- Every write compared with the TMS timeline, to prove zero duplicates.
- Delivery success of agent-booked re-attempts against desk-booked ones.

## Role-play: "Your bot rescheduled my parcel for the wrong day"

Say first: the courier is penalised for a wrong booking, so the design goal is that a wrong
booking needs two mistakes, ours and the customer's.

**What has to happen before any re-attempt is written** (all in `backend/app/agent/machine.py`):

1. `rules.parse` gives a day offset and a slot. `_collect_reattempt` turns the offset into a date
   with `dates.date_for_offset`, in IST.
2. If the date is a Sunday or outside today + 3, `_closest_valid_day` picks another day and the
   customer is asked (`offer_next_valid_day`). We never move a date silently.
3. `confirm_reattempt` reads the day (with weekday and date, from `templates.day_label`) and the slot
   back in the customer's language. State becomes `awaiting_confirmation`.
4. Only a plain yes reaches `_write_outcome`. A bare "deliver it" counts as a yes only if the message
   starts with a yes-word (`_starts_with_yes`); "don't deliver it" gets the read-back again.
5. A "no" clears the pending outcome (`denied`). A different day or slot at this point replaces the
   pending one and is read back again; `test_change_of_mind_at_confirmation_writes_only_the_final_version_once`
   proves one write, with the final version.
6. `_write_outcome` checks the date once more, in case midnight passed while we waited.

**Where it can still go wrong, honestly:**

- The parser misreads the day (a weekday name, "parso", a date) and the customer says yes without
  reading. The read-back is the only defence. The timeline shows it: `message_sent` with template
  `confirm_reattempt`, then `tms_write_done` with the date and slot.
- The LLM fallback supplies the day. `llm._to_parsed` drops offset 0 and anything above 14, and the
  state machine validates the rest, but the model can still pick the wrong weekday. Same read-back.
- "Today morning" asked at 6 pm is accepted, because the TMS accepts it. Known gap.
- The customer changes their mind after the chat closed. `_after_close` never writes again; it hands
  the chat to the desk (`handed_to_ops`, reason `message_after_close`). This is deliberate: the TMS
  accepts a re-attempt even after an RTO, so a closed chat that kept writing could undo a decision.

**What the desk can do today:** see the chat, the timeline and the `tms_writes` row on the console,
take over and talk to the customer. They cannot change the booking from the console; they fix it in
the TMS and record the outcome on the chat. That is the first thing to build next: a "correct this booking" action that goes through
`writeback.execute_write`, so it is idempotent and lands on the timeline like any other write.

**If asked about idempotency:** the key is `sha256(awb | action | payload | conversation id)`. One
confirmed outcome of one conversation is written exactly once: a retry inside the conversation (crash,
lost response, a second yes) reuses the key and the outbox row. The conversation id is in the key
because the first version left it out, and then booking A, B and A again for one shipment across
conversations, or the same outcome under another TMS key, was answered from our own `done` row
without calling the TMS. The cost: the same outcome confirmed in two conversations is two TMS writes.

## Scoping: what was cut, and why

Rule used: the half of the score that is tested automatically (TMS client, conversation, write-back)
came first; everything else had to fit around it.

| Cut or kept small | Why | What it would take |
|---|---|---|
| WhatsApp or SMS channel | Needs third-party accounts and approval; the web chat proves the same flow | Channel code is thin: `api/chat.py` only translates HTTP to the state machine |
| Voice call (bonus) | Largest effort for the least certain result | Not started |
| Agent framework (ADK) | One Gemini call with a JSON schema is a single readable function | Nothing lost: the LLM has no tools by design |
| Generated replies | Nothing unreviewed may reach a customer; the guard can be proven over fixed templates | Would need output checking we cannot prove |
| Console login | Graders need no credentials | Auth in front of `/api/ops/*`; phones are already masked |
| Webhook signature check | The TMS signs nothing; we use a secret in the address, a limit, and re-read the event from the TMS | Verify a signature once the TMS documents one |
| Brand tone | Enforced: allowed actions and languages. Tone only switches first name / full name | A second set of templates per tone |
| Several server instances | One free instance; the scheduler and the SSE bus live in the process | Unique index on `conversations.awb`, a shared queue, a separate worker |
| Delivery success of re-attempts | The sandbox does not report it, so "rescued" means "booked" | Read the shipment status after the attempt date |
| Desk writes from the console | Takeover and chat were the mandatory part | See the role-play above |

If asked "what would you do with one more day": the correction action for the desk, then console
login, then a native-speaker pass over the Hindi and Tamil templates.
