import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, eventsUrl, getChat, sendChatMessage, type ChatView, type Message } from "../api";
import { useEventSource } from "../useEventSource";
import { usePageTitle } from "../usePageTitle";
import { CHAT_TEXT, HTML_LANG } from "../chatText";
import { MessageBubble } from "../components/MessageBubble";
import { mergeMessages, newPending, withPending, type PendingMessage } from "../messageOrder";
import { PanelStatus } from "../components/PanelStatus";

/** The server's limit for one message (MAX_TEXT_LENGTH in backend/app/api/chat.py). */
const MAX_MESSAGE_LENGTH = 2000;

export default function CustomerChat() {
  const { conversationId = "" } = useParams();
  const queryClient = useQueryClient();
  const chatKey = ["chat", conversationId];
  usePageTitle("Your delivery | Dellivery");

  // A reload may have started before the newest reply was saved. Merging keeps that reply on
  // screen, where replacing the list would make it vanish until the next reload.
  const loadChat = async () => {
    const fresh = await getChat(conversationId);
    const shown = queryClient.getQueryData<ChatView>(chatKey)?.messages ?? [];
    return { ...fresh, messages: mergeMessages(shown, fresh.messages) };
  };
  const chat = useQuery({ queryKey: chatKey, queryFn: loadChat });

  // The query cache is the single list of messages; replies and live events are merged into it.
  const addMessages = (incoming: Message[]) => {
    queryClient.setQueryData<ChatView>(chatKey, (current) =>
      current ? { ...current, messages: mergeMessages(current.messages, incoming) } : current,
    );
  };

  // Messages from the support team and the reminder arrive on the event stream.
  // Only once the chat has loaded: with a wrong link the stream would be refused again and again.
  useEventSource<Message>(
    chat.data ? eventsUrl(`/api/chat/${conversationId}/events`) : null,
    "message",
    (message) => {
      addMessages([message]);
      // A new message can also mean a new state (closed, opted out), so reload it.
      queryClient.invalidateQueries({ queryKey: chatKey });
    },
    // The stream has just opened or reopened. The server does not replay what was sent
    // while it was down, so reload the chat to pick up any message that was missed.
    () => queryClient.invalidateQueries({ queryKey: chatKey }),
  );

  // The customer's own messages are shown at once, in their final place, until the server's
  // copy arrives (see messageOrder.ts). A list, because a quick second message can be sent
  // before the copy of the first one has come back.
  const [text, setText] = useState("");
  const [pending, setPending] = useState<PendingMessage[]>([]);
  const messages = chat.data?.messages ?? [];

  const send = useMutation({
    mutationFn: (message: PendingMessage) => sendChatMessage(conversationId, message.text),
    onSuccess: (result, message) => {
      setPending((list) => list.map((p) => (p.key === message.key ? { ...p, sent: true } : p)));
      queryClient.setQueryData<ChatView>(chatKey, (current) =>
        current && {
          ...current,
          state: result.state,
          quick_replies: result.quick_replies,
          messages: mergeMessages(current.messages, result.messages),
        },
      );
      // Fetches the server's copy of the customer's message. Not awaited: it takes a few
      // seconds on a slow connection and must not lock the send button.
      queryClient.invalidateQueries({ queryKey: chatKey });
    },
    // Not sent: take the message out of the chat and give the text back.
    onError: (_error, message) => {
      setPending((list) => list.filter((p) => p.key !== message.key));
      setText((typed) => [message.text, typed].filter(Boolean).join(" "));
    },
  });

  const sendText = (body: string) => {
    if (!body || send.isPending) return;
    const message = newPending(body, "customer", messages);
    setPending((list) => [...list, message]);
    send.mutate(message);
  };
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!text.trim() || send.isPending) return;
    sendText(text.trim());
    setText("");
  };

  // Keep the newest message in view.
  const scroller = useRef<HTMLElement>(null);
  useEffect(() => {
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [messages.length, pending.length, send.isPending, chat.data?.quick_replies.length]);

  const state = chat.data?.state;
  const optedOut = state === "opted_out";
  const ended = state === "closed" || optedOut;
  const agentAnswers = state === "opened" || state === "collecting" || state === "awaiting_confirmation";
  const quickReplies = send.isPending ? [] : (chat.data?.quick_replies ?? []);

  // The words around the chat follow the customer's language, as the agent does. English until it is known.
  const language = chat.data?.language ?? "en";
  const words = CHAT_TEXT[language] ?? CHAT_TEXT.en;
  const sendStatus = send.error instanceof ApiError ? send.error.status : 0;
  let sendError = words.notSent;
  // 422: the server refused the text itself. The input is never empty, so it is too long.
  if (sendStatus === 422) sendError = words.tooLong;
  if (sendStatus === 429) sendError = words.tooMany;

  return (
    // h-dvh follows the visible height on phones, so the input stays above the on-screen keyboard.
    <div lang={HTML_LANG[language]} className="mx-auto flex h-dvh max-w-md flex-col bg-[#ece5dd] shadow-lg">
      <header className="flex items-center gap-3 bg-teal-700 px-4 py-3 text-white">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-white/20 text-lg font-semibold" aria-hidden>
          D
        </div>
        <div className="min-w-0">
          <div className="truncate font-semibold">{chat.data?.brand ?? "Your order"}</div>
          <div className="text-xs text-teal-100">{words.deliveredBy}</div>
        </div>
      </header>

      <main ref={scroller} tabIndex={0} className="no-scrollbar flex-1 space-y-2 overflow-y-auto px-3 py-3" aria-live="polite">
        {!chat.data && (
          <div className="rounded-lg bg-white/80">
            <PanelStatus query={chat} what="your conversation" />
          </div>
        )}
        {withPending(messages, pending).map(({ key, message, sending }) => (
          <MessageBubble key={key} message={message} pending={sending} rightSide="customer" sendingText={words.sending} opsLabel={words.supportTeam} />
        ))}
        {send.isPending && agentAnswers && (
          <div className="flex w-fit gap-1 rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3" role="status" aria-label={words.writing}>
            {[0, 150, 300].map((delay) => (
              <span key={delay} className="h-2 w-2 animate-bounce rounded-full bg-slate-400 motion-reduce:animate-none" style={{ animationDelay: `${delay}ms` }} />
            ))}
          </div>
        )}
      </main>

      {ended && (
        <div className="bg-slate-200 px-4 py-2 text-center text-xs text-slate-700" role="status">
          {optedOut ? words.endedOptedOut : words.ended}
        </div>
      )}

      {quickReplies.length > 0 && (
        <div className="flex flex-wrap justify-end gap-2 px-3 pb-2" aria-label={words.quickReplies}>
          {quickReplies.map((reply) => (
            <button
              key={reply}
              onClick={() => sendText(reply)}
              className="min-h-11 rounded-full border border-teal-700 bg-white px-4 text-[15px] font-medium text-teal-800 first-letter:uppercase hover:bg-teal-50"
            >
              {reply}
            </button>
          ))}
        </div>
      )}

      <form onSubmit={submit} className="bg-slate-100 px-2 py-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]">
        {send.isError && <p className="mb-1 px-2 text-xs text-rose-700">{sendError}</p>}
        <div className="flex items-center gap-2">
          <input
            aria-label={words.message}
            className="min-w-0 flex-1 rounded-full border border-slate-300 bg-white px-4 py-2.5 text-[15px] disabled:bg-slate-200 disabled:text-slate-500"
            placeholder={optedOut ? words.turnedOff : words.placeholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_MESSAGE_LENGTH}
            disabled={!chat.data || optedOut}
            autoComplete="off"
          />
          <button
            type="submit"
            aria-label={words.send}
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
