// Plain sentences for the timeline. The backend stores codes, never message text,
// so the timeline holds no personal details; the wording lives here.

import type { TimelineEvent } from "./api";
import { humanise } from "./format";

/** What the agent's message did, by template key. Openings are handled below. */
const MESSAGES: Record<string, string> = {
  ask_day_and_slot: "Asked for a delivery day and time",
  ask_day: "Asked for a delivery day",
  ask_slot: "Asked for a time of day",
  offer_next_valid_day: "Offered the nearest possible day",
  no_valid_day: "Said that day is not possible",
  ask_address: "Asked for the full address",
  ask_line1: "Asked for the house number and street",
  ask_landmark: "Asked for a landmark",
  ask_pincode: "Asked for the pincode",
  pincode_invalid: "Asked for the pincode again: not valid",
  pincode_not_serviceable: "Asked for another pincode: not served",
  confirm_reattempt: "Read the new delivery slot back",
  confirm_address: "Read the new address back",
  confirm_address_no_landmark: "Read the new address back (no landmark)",
  confirm_prepaid: "Asked to confirm online payment",
  confirm_rto: "Asked to confirm the return",
  done_reattempt: "Told the customer the slot is booked",
  done_address: "Told the customer the address is updated",
  done_prepaid: "Sent the payment link",
  done_prepaid_no_link: "Told the customer how to get the payment link",
  done_rto: "Told the customer the parcel is going back",
  denied: "Asked what to change",
  opt_out_confirmed: "Confirmed that messages will stop",
  close_politely: "Ended the chat politely",
  redirect: "Steered back to the delivery",
  no_promise: "Declined a discount or refund",
  clarify: "Asked again: the reply was not clear",
  action_not_available: "Said the brand does not allow this",
  reminder: "Sent the reminder",
  handed_to_ops: "Told the customer the desk will help",
  write_failed: "Told the customer the desk will follow up",
};

const EVENTS: Record<string, string> = {
  ndr_received: "Delivery failed",
  message_received: "Customer replied",
  llm_fallback_used: "AI helped to read the reply",
  llm_fallback_failed: "AI could not read the reply",
  pincode_rejected: "Pincode rejected",
  payment_link_missing: "The TMS sent no payment link",
  conversation_closed: "Conversation closed",
  conversation_superseded: "Replaced by a newer conversation",
  handed_to_ops: "Handed to the desk",
  reminder_sent: "Reminder recorded",
  human_takeover: "Desk took over",
  human_release: "Handed back to the agent",
  ops_message_sent: "Desk sent a message",
  ops_resolved: "Desk closed the chat",
  chat_invite_prepared: "Chat invite prepared",
};

const WRITES: Record<string, string> = {
  reattempt: "New delivery slot",
  address: "New address",
  "payment-mode": "Switch to online payment",
  rto: "Return to seller",
  "opt-out": "Opt-out",
};

const HANDOVER_REASONS: Record<string, string> = {
  no_reply: "The customer did not reply",
  not_understood: "Three replies in a row were not clear",
  write_failed: "The TMS could not be updated",
  write_interrupted: "A TMS write was interrupted: check the shipment there",
  no_house_number: "The customer gave no house number",
  message_after_close: "The customer wrote again after the chat was closed",
};

export interface TimelineText {
  title: string;
  note: string;
  failed: boolean;
}

export function timelineText(event: TimelineEvent): TimelineText {
  const detail = event.detail ?? {};
  // A detail value as text; an empty string when it is missing or null.
  const get = (key: string) => (detail[key] === undefined || detail[key] === null ? "" : String(detail[key]));

  if (event.type === "message_sent") {
    const key = get("template");
    if (key.startsWith("opening_")) return { title: "Sent the first message", note: "", failed: false };
    return { title: MESSAGES[key] ?? humanise(key || "message_sent"), note: "", failed: false };
  }

  if (event.type === "tms_write_done" || event.type === "tms_write_failed") {
    const failed = event.type === "tms_write_failed";
    const what = WRITES[get("action")] ?? humanise(get("action"));
    const facts = [
      [get("date"), get("slot")].filter(Boolean).join(", "),
      get("pincode") && `Pincode ${get("pincode")}`,
      get("error_code") && `Error ${get("error_code")}`,
    ];
    return { title: `${what} ${failed ? "not saved in the TMS" : "saved in the TMS"}`, note: facts.filter(Boolean).join(" · "), failed };
  }

  let note = "";
  if (event.type === "ndr_received") note = humanise(get("reason_code"));
  if (event.type === "conversation_closed") note = `Outcome: ${humanise(get("outcome"))}`;
  if (event.type === "handed_to_ops") note = HANDOVER_REASONS[get("reason")] ?? humanise(get("reason"));
  if (event.type === "pincode_rejected") note = get("reason") === "pincode_not_serviceable" ? "We do not deliver there" : "Not a valid pincode";
  if (event.type === "ops_resolved") {
    // The server leaves a note out when it may contain personal details it cannot mask.
    const about = detail.note_withheld ? "Note not kept: it may hold personal details" : get("note");
    note = [`Outcome: ${humanise(get("outcome"))}`, about].filter(Boolean).join(" · ");
  }
  return { title: EVENTS[event.type] ?? humanise(event.type), note, failed: false };
}
