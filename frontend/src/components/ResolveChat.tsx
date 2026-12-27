import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { DESK_OUTCOMES, resolveConversation, type ConversationDetail, type ConversationSummary, type DeskOutcome } from "../api";
import { humanise } from "../format";

/** The same rule as the server: a person has the chat, it is still open, and nothing is being written. */
function canResolve(c: ConversationSummary): boolean {
  const personHasIt = c.human_takeover || c.state === "handed_to_ops";
  return personHasIt && !c.opted_out && c.state !== "closed" && c.state !== "writing";
}

/** Lets the desk finish a chat. It records what the person did; it does not write to the TMS. */
export function ResolveChat({ conversation }: { conversation: ConversationSummary }) {
  const queryClient = useQueryClient();
  const [outcome, setOutcome] = useState<DeskOutcome | "">("");
  const [note, setNote] = useState("");

  const resolve = useMutation({
    mutationFn: (chosen: DeskOutcome) => resolveConversation(conversation.id, chosen, note.trim()),
    onSuccess: (updated) => {
      queryClient.setQueryData<ConversationDetail>(["conversation", conversation.id], (current) =>
        current && { ...current, conversation: updated },
      );
      for (const key of [["conversation", conversation.id], ["conversations"], ["metrics"]]) {
        queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });

  if (!canResolve(conversation)) return null;

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!outcome || resolve.isPending) return;
    // There is no way back from "closed", so ask once more.
    if (window.confirm(`Close this chat with the outcome "${humanise(outcome)}"? This cannot be undone, and it does not write to the TMS.`)) {
      resolve.mutate(outcome);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-2 border-b border-slate-200 px-4 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <select
          aria-label="Outcome"
          className="rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800"
          value={outcome}
          onChange={(e) => setOutcome(e.target.value as DeskOutcome | "")}
        >
          <option value="">Choose the outcome…</option>
          {DESK_OUTCOMES.map((o) => <option key={o} value={o}>{humanise(o)}</option>)}
        </select>
        <input
          aria-label="Note"
          placeholder="Note (optional, no personal details)"
          maxLength={500}
          className="min-w-40 flex-1 rounded-md border border-slate-300 px-2 py-1.5 text-sm"
          value={note}
          onChange={(e) => setNote(e.target.value)}
        />
        <button
          type="submit"
          disabled={!outcome || resolve.isPending}
          className="rounded-md bg-teal-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-40"
        >
          {resolve.isPending ? "Closing…" : "Close chat"}
        </button>
      </div>
      <p className="text-xs text-slate-500">Record the outcome. Make the change in the TMS first; this does not write to it.</p>
      {resolve.isError && <p className="text-xs text-rose-700">Not closed: {resolve.error.message}</p>}
    </form>
  );
}
