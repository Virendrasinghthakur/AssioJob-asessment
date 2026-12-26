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
import { InviteCustomer } from "./InviteCustomer";
import { MessageBubble } from "./MessageBubble";
import { PanelStatus } from "./PanelStatus";
import { PlainBadge, StateBadge, TakeoverBadge } from "./StateBadge";

function SectionTitle({ children }: { children: React.ReactNode }) {
  return <h3 className="mb-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500">{children}</h3>;
}

function ShipmentCard({ shipment }: { shipment: Shipment }) {
  const rows: [string, string][] = [
    ["AWB", shipment.awb],
    ["Brand", shipment.brand],
    ["NDR reason", humanise(shipment.reason_code)],
    ["Payment", shipment.cod_amount === null ? shipment.payment_mode : `${shipment.payment_mode} · ${rupees(shipment.cod_amount)}`],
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

/** Detail is a small free-form object; show it as "key: value" pairs. */
function detailText(detail: TimelineEvent["detail"]): string {
  if (!detail) return "";
  return Object.entries(detail)
    .map(([key, value]) => `${humanise(key)}: ${typeof value === "object" ? JSON.stringify(value) : String(value)}`)
    .join(" · ");
}

function Timeline({ events }: { events: TimelineEvent[] }) {
  return (
    <div>
      <SectionTitle>Timeline</SectionTitle>
      {events.length === 0 && <p className="text-sm text-slate-500">No events yet.</p>}
      <ol className="space-y-2 border-l-2 border-slate-200 pl-3">
        {events.map((event) => (
          <li key={event.id} className="text-sm">
            <div className="flex items-baseline justify-between gap-2">
              <span className={`font-medium ${event.type.includes("failed") ? "text-rose-700" : "text-slate-900"}`}>{humanise(event.type)}</span>
              <span className="shrink-0 text-xs text-slate-500">{dateTime(event.created_at)}</span>
            </div>
            {event.detail && <div className="break-words text-xs text-slate-600">{detailText(event.detail)}</div>}
          </li>
        ))}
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
            {writes.map((write, index) => (
              <tr key={index} title={write.payload ? JSON.stringify(write.payload) : undefined}>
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

/** The message thread and the reply box (enabled only during takeover). */
function Thread({ detail }: { detail: Detail }) {
  const { conversation, messages } = detail;
  const queryClient = useQueryClient();
  const [text, setText] = useState("");
  const scroller = useRef<HTMLDivElement>(null);

  // Keep the newest message in view.
  useEffect(() => {
    // Scroll the message area itself; scrollIntoView would also move the whole page.
    if (scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [conversation.id, messages.length]);

  const send = useMutation({
    mutationFn: (body: string) => sendOpsMessage(conversation.id, body),
    onSuccess: () => {
      setText("");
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
    if (body && canReply && !send.isPending) send.mutate(body);
  };

  return (
    <div className="flex min-h-80 flex-col xl:min-h-0">
      <div ref={scroller} className="max-h-[32rem] flex-1 space-y-2 overflow-y-auto bg-slate-50 p-3 xl:max-h-none">
        {messages.length === 0 && <p className="p-4 text-center text-sm text-slate-500">No messages yet.</p>}
        {messages.map((message) => (
          <MessageBubble key={message.id} message={message} rightSide="desk" />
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
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["conversation", conversation.id] });
      queryClient.invalidateQueries({ queryKey: ["conversations"] });
    },
  });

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

  const frame = "flex min-h-0 flex-col rounded-lg border border-slate-200 bg-white";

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
      <Header detail={detail} />
      {/* The key resets the panel, so one customer's invite never shows under another. */}
      <InviteCustomer key={detail.conversation.id} conversation={detail.conversation} />
      {/* Chat on the left, facts on the right; stacked on narrower screens. */}
      <div className="grid min-h-0 flex-1 grid-cols-1 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <Thread detail={detail} />
        <div className="space-y-5 overflow-y-auto border-t border-slate-200 p-4 xl:border-l xl:border-t-0">
          <ShipmentCard shipment={detail.shipment} />
          <TmsWrites writes={detail.tms_writes} />
          <Timeline events={detail.timeline} />
        </div>
      </div>
    </section>
  );
}
