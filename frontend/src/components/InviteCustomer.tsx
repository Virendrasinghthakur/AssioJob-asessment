import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { prepareInvite, type ConversationSummary } from "../api";

const BUTTON = "rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50";

/**
 * Gets the chat link to the customer: the server writes the message, a person sends it.
 * WhatsApp opens without a number, because the console never receives the full phone number;
 * the desk picks the contact there.
 */
export function InviteCustomer({ conversation }: { conversation: ConversationSummary }) {
  const [copied, setCopied] = useState(false);
  const invite = useMutation({
    mutationFn: () => prepareInvite(conversation.id),
    onSuccess: () => setCopied(false),
  });

  // Nobody may be invited after opting out, and a closed chat has nothing left to ask.
  if (conversation.opted_out || conversation.state === "closed") return null;

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      setCopied(false); // the browser refused; the text can still be selected by hand
    }
  };

  return (
    <div className="space-y-2 border-b border-slate-200 px-4 py-2">
      <div className="flex flex-wrap items-center gap-2">
        <button className={BUTTON} onClick={() => invite.mutate()} disabled={invite.isPending}>
          {invite.isPending ? "Preparing…" : "Invite customer"}
        </button>
        <span className="text-xs text-slate-500">Prepares a message with the chat link. You send it.</span>
      </div>
      {invite.isError && <p className="text-xs text-rose-700">{invite.error.message}</p>}
      {invite.data && (
        <>
          <textarea
            readOnly
            rows={3}
            aria-label="Invite message"
            className="w-full rounded-md border border-slate-300 bg-slate-50 px-3 py-2 text-sm text-slate-800"
            value={invite.data.text}
          />
          <div className="flex flex-wrap gap-2">
            <button className={BUTTON} onClick={() => copy(invite.data.text)}>
              {copied ? "Copied" : "Copy message"}
            </button>
            <a className={BUTTON} href={`https://wa.me/?text=${encodeURIComponent(invite.data.text)}`} target="_blank" rel="noreferrer">
              Open in WhatsApp ↗
            </a>
          </div>
        </>
      )}
    </div>
  );
}
