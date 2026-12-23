import type { ConversationState } from "../api";
import { humanise } from "../format";

// One colour per state, used everywhere a state is shown.
const STATE_STYLES: Record<ConversationState, string> = {
  opened: "bg-slate-100 text-slate-700 ring-slate-300",
  collecting: "bg-sky-50 text-sky-800 ring-sky-300",
  awaiting_confirmation: "bg-violet-50 text-violet-800 ring-violet-300",
  writing: "bg-amber-50 text-amber-800 ring-amber-300",
  closed: "bg-emerald-50 text-emerald-800 ring-emerald-300",
  handed_to_ops: "bg-rose-50 text-rose-800 ring-rose-300",
  opted_out: "bg-slate-700 text-white ring-slate-700",
};

const BASE = "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

export function StateBadge({ state }: { state: ConversationState }) {
  const style = STATE_STYLES[state] ?? STATE_STYLES.opened;
  return <span className={`${BASE} ${style}`}>{humanise(state)}</span>;
}

/** Shown next to the state while a person on the desk is handling the chat. */
export function TakeoverBadge() {
  return <span className={`${BASE} bg-orange-50 text-orange-800 ring-orange-300`}>Human takeover</span>;
}

/** Neutral badge for secondary facts (language, outcome, write status). */
export function PlainBadge({ children }: { children: React.ReactNode }) {
  return <span className={`${BASE} bg-white text-slate-600 ring-slate-300`}>{children}</span>;
}
