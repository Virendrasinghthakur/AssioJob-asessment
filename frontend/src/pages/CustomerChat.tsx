import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { eventsUrl, getChat, sendChatMessage, type ChatView, type Message } from "../api";
import { useEventSource } from "../useEventSource";
import { MessageBubble } from "../components/MessageBubble";
import { PanelStatus } from "../components/PanelStatus";

/** Adds messages to a list, skipping any id already present (POST replies and the event stream can overlap). */
function mergeMessages(existing: Message[], incoming: Message[]): Message[] {
  const seen = new Set(existing.map((m) => m.id));
  const fresh = incoming.filter((m) => !seen.has(m.id));
  return fresh.length === 0 ? existing : [...existing, ...fresh];
}

export default function CustomerChat() {
  const { conversationId = "" } = useParams();
  const queryClient = useQueryClient();
  const chatKey = ["chat", conversationId];

  const chat = useQuery({ queryKey: chatKey, queryFn: () => getChat(conversationId) });

  // The query cache is the single list of messages; replies and live events are merged into it.
  const addMessages = (incoming: Message[]) => {
    queryClient.setQueryData<ChatView>(chatKey, (current) =>
      current ? { ...current, messages: mergeMessages(current.messages, incoming) } : current,
    );
  };

  // Messages from the support team and the reminder arrive on the event stream.
  useEventSource<Message>(eventsUrl(`/api/chat/${conversationId}/events`), "message", (message) => {
    addMessages([message]);
    // A new message can also mean a new state (closed, opted out), so reload it.
    queryClient.invalidateQueries({ queryKey: chatKey });
  });

  // The customer's own message is shown at once, greyed, until the server answers.
  const [text, setText] = useState("");
  // `knownCount` is how many messages were on screen when it was sent (see `showPending` below).
  const [pending, setPending] = useState<{ text: string; knownCount: number } | null>(null);

  const send = useMutation({
    mutationFn: (body: string) => sendChatMessage(conversationId, body),
    onSuccess: (result) => {
      addMessages(result.messages);
      // The reply does not include the customer's saved message or the new state, so reload both.
      // Not awaited: the reload takes a few seconds on a slow connection, and until it ended the
      // send button stayed locked, so a quick "yes" typed after the agent's question was ignored.
      // The greyed copy stays on screen until the reload brings the saved one (see `showPending`).
      queryClient.invalidateQueries({ queryKey: chatKey });
    },
    // Not sent: remove the greyed copy (the text goes back into the box, see `submit`).
    onError: () => setPending(null),
  });

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const body = text.trim();
    if (!body || send.isPending) return;
    setPending({ text: body, knownCount: chat.data?.messages.length ?? 0 });
    setText("");
    send.mutate(body, { onError: () => setText(body) }); // give the text back if sending failed
  };

  // Keep the newest message in view.
  const scroller = useRef<HTMLElement>(null);
  const messageCount = chat.data?.messages.length ?? 0;
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [messageCount, pending]);

  // If the saved copy of the customer's message has already arrived (through the event stream
  // or a reload), hide the greyed copy so the message is not shown twice.
  const alreadySaved =
    pending !== null &&
    (chat.data?.messages ?? []).slice(pending.knownCount).some((m) => m.sender === "customer" && m.text === pending.text);
  const showPending = pending !== null && !alreadySaved;

  const state = chat.data?.state;
  const optedOut = state === "opted_out";
  const ended = state === "closed" || optedOut;

  return (
    // h-dvh follows the visible height on phones, so the input stays above the on-screen keyboard.
    <div className="mx-auto flex h-dvh max-w-md flex-col bg-[#ece5dd] shadow-lg">
      <header className="flex items-center gap-3 bg-teal-700 px-4 py-3 text-white">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/20 text-lg font-semibold" aria-hidden>
          D
        </div>
        <div className="min-w-0">
          <div className="truncate font-semibold">{chat.data?.brand ?? "Your order"}</div>
          <div className="text-xs text-teal-100">Delivered by Dellivery</div>
        </div>
      </header>

      <main ref={scroller} className="flex-1 space-y-2 overflow-y-auto px-3 py-3" aria-live="polite">
        {!chat.data && (
          <div className="rounded-lg bg-white/80">
            <PanelStatus query={chat} what="your conversation" />
          </div>
        )}
        {chat.data?.messages.map((message) => (
          <MessageBubble key={message.id} message={message} rightSide="customer" />
        ))}
        {showPending && (
          <MessageBubble
            pending
            rightSide="customer"
            message={{ id: "pending", sender: "customer", text: pending.text, created_at: new Date().toISOString() }}
          />
        )}
      </main>

      {ended && (
        <div className="bg-slate-200 px-4 py-2 text-center text-xs text-slate-700" role="status">
          {optedOut
            ? "This conversation has ended. You will not receive any more messages."
            : "This conversation has ended. Thank you."}
        </div>
      )}

      <form onSubmit={submit} className="bg-slate-100 px-2 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
        {send.isError && <p className="mb-1 px-2 text-xs text-rose-700">Message not sent. Please try again.</p>}
        <div className="flex items-center gap-2">
          <input
            aria-label="Message"
            className="min-w-0 flex-1 rounded-full border border-slate-300 bg-white px-4 py-2.5 text-[15px] disabled:bg-slate-200 disabled:text-slate-500"
            placeholder={optedOut ? "Messaging is turned off" : "Type a message"}
            value={text}
            onChange={(e) => setText(e.target.value)}
            disabled={!chat.data || optedOut}
            autoComplete="off"
          />
          <button
            type="submit"
            aria-label="Send"
            disabled={!chat.data || optedOut || !text.trim() || send.isPending}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-teal-700 text-white disabled:opacity-40"
          >
            <svg viewBox="0 0 24 24" className="h-5 w-5" fill="currentColor" aria-hidden>
              <path d="M3 20.5 21 12 3 3.5v6.6l11 1.9-11 1.9z" />
            </svg>
          </button>
        </div>
      </form>
    </div>
  );
}
