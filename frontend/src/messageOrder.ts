// Keeps chat messages in the right order while some of them are still on their way.
//
// A sent message is shown before the server has saved it. It used to be drawn at the
// bottom of the chat, so when the reply arrived first the message sat below its own
// answer and jumped up seconds later. Now each one remembers which message it was
// written after, and stays there.

import type { Message, Sender } from "./api";

export interface PendingMessage {
  key: string;
  sender: Sender;
  text: string;
  created_at: string;
  afterId: string | null; // the last message on screen when it was sent
  sent: boolean; // the server has it, only its saved copy is not loaded yet
}

let counter = 0;

export function newPending(text: string, sender: Sender, messages: Message[]): PendingMessage {
  counter += 1;
  return {
    key: `pending-${counter}`,
    sender,
    text,
    created_at: new Date().toISOString(),
    afterId: messages.at(-1)?.id ?? null,
    sent: false,
  };
}

/** Joins two lists without duplicates, in the order the server stored the messages. */
export function mergeMessages(existing: Message[], incoming: Message[]): Message[] {
  const byId = new Map([...existing, ...incoming].map((m) => [m.id, m]));
  // The server numbers its messages. Ids in the sample data are not numbers: use the time there.
  return [...byId.values()].sort((a, b) => Number(a.id) - Number(b.id) || a.created_at.localeCompare(b.created_at));
}

export interface ChatRow {
  key: string; // stays the same when the server's copy replaces the message on screen
  message: Message;
  sending: boolean;
}

/**
 * The list to draw: the saved messages, plus every sent one whose saved copy is not loaded yet.
 *
 * `pending` holds everything sent from this page, oldest first. Each saved message can stand
 * for only one of them, so "yes" sent twice stays two messages. A message is placed after the
 * one it was written under, and never above something sent before it.
 */
export function withPending(messages: Message[], pending: PendingMessage[]): ChatRow[] {
  const rows: ChatRow[] = messages.map((message) => ({ key: message.id, message, sending: false }));
  const taken = new Set<string>();
  let previous = -1; // the row of the message sent before this one

  for (const p of pending) {
    const anchor = rows.findIndex((row) => row.message.id === p.afterId);
    const saved = rows.findIndex(
      (row, index) => index > anchor && row.message.sender === p.sender && row.message.text === p.text && !taken.has(row.message.id),
    );
    if (saved >= 0) {
      taken.add(rows[saved].message.id);
      rows[saved].key = p.key;
      previous = saved;
      continue;
    }
    previous = Math.max(anchor, previous) + 1;
    taken.add(p.key);
    rows.splice(previous, 0, {
      key: p.key,
      message: { id: p.key, sender: p.sender, text: p.text, created_at: p.created_at },
      sending: !p.sent,
    });
  }
  return rows;
}
