import type { Message } from "../api";
import { clockTime } from "../format";

interface Props {
  message: Message;
  /** Which sender sits on the right: "customer" on the customer's phone, "desk" (agent and ops) on the console. */
  rightSide: "customer" | "desk";
  /** Greyed out while the message is still being sent. */
  pending?: boolean;
  /** The customer's page passes these in the customer's language; the desk reads English. */
  sendingText?: string;
  opsLabel?: string;
}

const SENDER_LABELS = { agent: "AI agent", customer: "Customer", ops: "Support team" };

export function MessageBubble({ message, rightSide, pending = false, sendingText = "Sending…", opsLabel = SENDER_LABELS.ops }: Props) {
  const isCustomer = message.sender === "customer";
  const onRight = rightSide === "customer" ? isCustomer : !isCustomer;

  // The customer only needs a label on human (ops) messages; the desk sees a label on every message.
  const showLabel = rightSide === "desk" || message.sender === "ops";

  let colours = "bg-white text-slate-900 border border-slate-200";
  if (onRight) colours = "bg-teal-700 text-white";
  if (message.sender === "ops") colours = "bg-orange-50 text-slate-900 border border-orange-200";

  return (
    <div className={`flex ${onRight ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[min(82%,40rem)] rounded-2xl px-3 py-2 shadow-sm ${colours} ${onRight ? "rounded-br-sm" : "rounded-bl-sm"} ${pending ? "opacity-60" : ""}`}>
        {showLabel && (
          <div className={`mb-0.5 text-[11px] font-semibold ${message.sender === "ops" ? "text-orange-800" : onRight ? "text-teal-100" : "text-slate-500"}`}>
            {message.sender === "ops" ? opsLabel : SENDER_LABELS[message.sender]}
          </div>
        )}
        {/* whitespace-pre-wrap keeps line breaks; break-words stops long links overflowing on a 360px screen. */}
        <p className="whitespace-pre-wrap break-words text-[15px] leading-relaxed">{message.text}</p>
        <div className={`mt-0.5 text-right text-[11px] ${onRight && message.sender !== "ops" ? "text-teal-100" : "text-slate-500"}`}>
          {pending ? sendingText : clockTime(message.created_at)}
        </div>
      </div>
    </div>
  );
}
