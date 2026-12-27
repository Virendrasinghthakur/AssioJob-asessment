import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  getConversation,
  release,
  sendOpsMessage,
  takeOver,
  type ConversationDetail as Detail,
  type Shipment,
  type TimelineEvent,
  type TmsWrite,
} from "../api";
import { dateTime, humanise, languageLabel, rupees } from "../format";
import { mergeMessages, newPending, withPending, type PendingMessage } from "../messageOrder";
import { timelineText } from "../timelineText";
import { useStoredFlag } from "../useStoredFlag";
import { CollapseButton } from "./CollapseButton";
import { InviteCustomer } from "./InviteCustomer";
import { MessageBubble } from "./MessageBubble";
import { PanelStatus } from "./PanelStatus";
import { ResolveChat } from "./ResolveChat";
import { PlainBadge, StateBadge, TakeoverBadge } from "./StateBadge";

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">{children}</h3>;
}

/** "COD · ₹399", or that the customer has switched to paying online. */
function paymentText(shipment: Shipment): string {
  const mode = shipment.payment_mode === "PREPAID_PENDING" ? "Online, waiting for payment" : shipment.payment_mode;
  return shipment.cod_amount === null ? mode : `${mode} · ${rupees(shipment.cod_amount)}`;
}

function ShipmentCard({ shipment }: { shipment: Shipment }) {
  const rows: [string, string][] = [
    ["AWB", shipment.awb],
    ["Brand", shipment.brand],
    ["NDR reason", humanise(shipment.reason_code)],
    ["Payment", paymentText(shipment)],
    ["Customer", `${shipment.customer_name} · ${shipment.customer_phone_masked}`],
    ["Address", [shipment.address_line1, shipment.landmark, shipment.city, shipment.pincode].filter(Boolean).join(", ")],
  ];
  return (
    <div>
      <SectionTitle>Shipment</SectionTitle>
      <dl className="grid grid-cols-[6rem_1fr] gap-x-2 gap-y-1 text-sm">
        {rows.map(([label, value]) => (
          <div key={label} className="contents">
            <dt className="text-slate-500">{label}</dt>
            <dd className="break-words text-slate-900">{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Timeline({ events }: { events: TimelineEvent[] }) {
  return (
    <div>
      <SectionTitle>Timeline</SectionTitle>
      {events.length === 0 && <p className="text-sm text-slate-500">No events yet.</p>}
      <ol className="space-y-2 border-l-2 border-slate-200 pl-3">
        {events.map((event) => {
          const { title, note, failed } = timelineText(event);
          return (
            <li key={event.id} className="text-sm">
              <div className="flex items-baseline justify-between gap-2">
                <span className={`font-medium ${failed ? "text-rose-700" : "text-slate-900"}`}>{title}</span>
                <span className="shrink-0 text-xs text-slate-500">{dateTime(event.created_at)}</span>
              </div>
              {note && <div className="break-words text-xs text-slate-600">{note}</div>}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function TmsWrites({ writes }: { writes: TmsWrite[] }) {
  return (
    <div>
      <SectionTitle>TMS writes</SectionTitle>
      {writes.length === 0 ? (
        <p className="text-sm text-slate-500">Nothing written to the TMS yet.</p>
      ) : (
        <table className="w-full text-left text-sm">
          <thead className="text-xs text-slate-500">
            <tr>
              <th className="py-1 font-medium">Action</th>
              <th className="py-1 font-medium">Status</th>
              <th className="py-1 text-right font-medium">Attempts</th>
              <th className="py-1 pl-3 font-medium">Error code</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {writes.map((write) => (
              <tr key={write.id} title={write.payload ? JSON.stringify(write.payload) : undefined}>
                <td className="py-1.5 text-slate-900">{humanise(write.action)}</td>
                <td className={`py-1.5 font-medium ${write.status === "failed" ? "text-rose-700" : write.status === "done" ? "text-emerald-700" : "text-amber-700"}`}>
                  {/* A symbol as well as colour, so the status does not rely on colour alone. */}
                  {write.status === "failed" ? "✕ " : write.status === "done" ? "✓ " : "… "}
                  {humanise(write.status)}
                </td>
                <td className="py-1.5 text-right tabular-nums text-slate-700">{write.attempts}</td>
                <td className="py-1.5 pl-3 font-mono text-xs text-slate-700">{write.error_code ?? "–"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

/** The server's limit for one message (MAX_TEXT_LENGTH in backend/app/api/chat.py). */
const MAX_MESSAGE_LENGTH = 2000;

/** The message thread and the reply box (enabled only during takeover). */
function Thread({ detail }: { detail: Detail }) {
  const { conversation, messages } = detail;
  const queryClient = useQueryClient();
  const [text, setText] = useState("");
  // Shown at once, in the right place, until the server's copy is loaded (see messageOrder.ts).
  const [pending, setPending] = useState<PendingMessage[]>([]);
  const scroller = useRef<HTMLDivElement>(null);

  // Keep the newest message in view.
  useEffect(() => {
    // Scroll the message area itself; scrollIntoView would also move the whole page.
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [conversation.id, messages.length, pending.length]);

  const send = useMutation({
    mutationFn: (message: PendingMessage) => sendOpsMessage(conversation.id, message.text),
    onError: (_error, message) => {
      setPending((list) => list.filter((p) => p.key !== message.key));
      setText((typed) => [message.text, typed].filter(Boolean).join(" ")); // give the text back
    },
    onSuccess: (saved, message) => {
      // The answer is the saved message, so show it now instead of waiting for the reload.
      queryClient.setQueryData<Detail>(["conversation", conversation.id], (current) =>
        current && { ...current, messages: mergeMessages(current.messages, [saved]) },
      );
      setPending((list) => list.map((p) => (p.key === message.key ? { ...p, sent: true } : p)));
      queryClient.invalidateQueries({ queryKey: ["conversation", conversation.id] });
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
  });

  const canReply = conversation.human_takeover && !conversation.opted_out;
  let placeholder = "Take over the conversation to reply";
  if (conversation.opted_out) placeholder = "Customer opted out: no more messages may be sent";
  else if (canReply) placeholder = "Reply to the customer as the support team…";

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const body = text.trim();
    if (!body || !canReply || send.isPending) return;
    const message = newPending(body, "ops", messages);
    setPending((list) => [...list, message]);
    setText("");
    send.mutate(message);
  };

  return (
    <div className="flex min-h-80 flex-col xl:min-h-0">
      <div ref={scroller} tabIndex={0} aria-label="Messages" className="no-scrollbar max-h-[32rem] flex-1 space-y-2 overflow-y-auto bg-slate-50 p-3 xl:max-h-none">
        {messages.length === 0 && <p className="p-4 text-center text-sm text-slate-500">No messages yet.</p>}
        {withPending(messages, pending).map(({ key, message, sending }) => (
          <MessageBubble key={key} message={message} pending={sending} rightSide="desk" />
        ))}
      </div>
      <form onSubmit={submit} className="border-t border-slate-200 p-2">
        {send.isError && <p className="mb-1 text-xs text-rose-700">Not sent: {send.error.message}</p>}
        <div className="flex gap-2">
          <input
            aria-label="Reply"
            className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm disabled:bg-slate-100 disabled:text-slate-500"
            placeholder={placeholder}
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={MAX_MESSAGE_LENGTH}
            disabled={!canReply}
          />
          <button
            type="submit"
            disabled={!canReply || !text.trim() || send.isPending}
            className="rounded-md bg-teal-700 px-4 py-2 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-40"
          >
            {send.isPending ? "Sending…" : "Send"}
          </button>
        </div>
      </form>
    </div>
  );
}

function Header({ detail }: { detail: Detail }) {
  const { conversation } = detail;
  const queryClient = useQueryClient();

  const toggle = useMutation({
    mutationFn: () => (conversation.human_takeover ? release(conversation.id) : takeOver(conversation.id)),
    onSuccess: (updated) => {
      // The answer is the conversation as it is now, so show it at once: on a slow database
      // the reload below takes seconds, and until then the button and the reply box would be wrong.
      queryClient.setQueryData<Detail>(["conversation", conversation.id], (current) =>
        current && { ...current, conversation: updated },
      );
      queryClient.invalidateQueries({ queryKey: ["conversation", conversation.id] });
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
  });

  // After the agent gave up (handed_to_ops) it stays silent even if the chat is handed back,
  // so that button would do nothing. The desk ends such a chat with ResolveChat instead.
  const handBackIsUseless = conversation.human_takeover && conversation.state === "handed_to_ops";

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="truncate text-lg font-semibold text-slate-900">{conversation.customer_name}</h2>
          <StateBadge state={conversation.state} />
          {conversation.human_takeover && <TakeoverBadge />}
          {conversation.outcome && <PlainBadge>Outcome: {humanise(conversation.outcome)}</PlainBadge>}
        </div>
        <div className="mt-0.5 text-sm text-slate-500">
          {conversation.customer_phone_masked} · {conversation.city} · {languageLabel(conversation.language)} ·{" "}
          <Link to={`/chat/${conversation.id}`} target="_blank" rel="noreferrer" className="text-teal-800 underline underline-offset-2">
            Customer view ↗
          </Link>
        </div>
      </div>
      <div className="text-right">
        {!handBackIsUseless && (
          <button
            onClick={() => toggle.mutate()}
            disabled={toggle.isPending || (conversation.opted_out && !conversation.human_takeover)}
            className={
              conversation.human_takeover
                ? "rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-50 disabled:opacity-50"
                : "rounded-md bg-orange-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-orange-700 disabled:opacity-50"
            }
          >
            {toggle.isPending ? "Working…" : conversation.human_takeover ? "Hand back to agent" : "Take over"}
          </button>
        )}
        {toggle.isError && <p className="mt-1 text-xs text-rose-700">{toggle.error.message}</p>}
      </div>
    </div>
  );
}

export function ConversationDetail({ conversationId }: { conversationId: string | null }) {
  const query = useQuery({
    queryKey: ["conversation", conversationId],
    queryFn: () => getConversation(conversationId!),
    enabled: conversationId !== null,
  });

  const [infoCollapsed, toggleInfo] = useStoredFlag("info-collapsed", false);

  const frame = "flex min-h-0 flex-1 flex-col rounded-lg border border-slate-200 bg-white";

  if (conversationId === null) {
    return (
      <section className={`${frame} items-center justify-center p-10 text-sm text-slate-500`}>
        Select a conversation to see the chat, the shipment and its timeline.
      </section>
    );
  }
  if (!query.data) {
    return (
      <section className={`${frame} justify-center`}>
        <PanelStatus query={query} what="the conversation" />
      </section>
    );
  }

  const detail = query.data;
  return (
    <section className={frame} aria-label="Selected conversation">
      {/* The keys below differ from each other because React needs that among neighbours.
          The key resets the header, so a takeover error from one conversation never shows on another. */}
      <Header key={`header-${detail.conversation.id}`} detail={detail} />
      {/* The key resets the panel, so one customer's invite never shows under another. */}
      <InviteCustomer key={`invite-${detail.conversation.id}`} conversation={detail.conversation} />
      <ResolveChat key={`resolve-${detail.conversation.id}`} conversation={detail.conversation} />
      {/* Chat on the left, facts on the right; stacked on narrower screens. */}
      <div className={`grid min-h-0 flex-1 grid-cols-1 ${infoCollapsed ? "xl:grid-cols-[minmax(0,1fr)_3rem]" : "xl:grid-cols-[minmax(0,1fr)_24rem]"}`}>
        {/* The key resets the reply box, so a draft never lands in another customer's chat. */}
        <Thread key={detail.conversation.id} detail={detail} />
        {infoCollapsed ? (
          <aside className="flex items-center gap-3 border-t border-slate-200 p-2 xl:flex-col xl:border-l xl:border-t-0">
            <CollapseButton collapsed onToggle={toggleInfo} what="shipment details" points="right" />
            <h3 className="text-sm font-semibold text-slate-700 xl:[writing-mode:vertical-rl]">Shipment details</h3>
          </aside>
        ) : (
          <aside tabIndex={0} aria-label="Shipment details" className="no-scrollbar relative space-y-5 overflow-y-auto border-t border-slate-200 p-4 xl:border-l xl:border-t-0">
            <div className="absolute right-2 top-2">
              <CollapseButton collapsed={false} onToggle={toggleInfo} what="shipment details" points="right" />
            </div>
            <ShipmentCard shipment={detail.shipment} />
            <TmsWrites writes={detail.tms_writes} />
            <Timeline events={detail.timeline} />
          </aside>
        )}
      </div>
    </section>
  );
}
