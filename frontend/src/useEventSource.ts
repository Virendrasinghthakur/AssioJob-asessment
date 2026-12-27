import { useEffect, useRef, useState } from "react";

/**
 * How long to wait before opening a new stream after the browser has given up on the old one:
 * 5 s, then 10, 20, 40, and never more than a minute. A server that keeps refusing is not
 * asked every few seconds for as long as the tab stays open.
 */
const REOPEN_AFTER_MS = 5000;
const REOPEN_AT_MOST_MS = 60_000;

/** True while this browser tab is the one on screen (not a background tab, not a minimised window). */
function usePageVisible(): boolean {
  const [visible, setVisible] = useState(document.visibilityState === "visible");
  useEffect(() => {
    const update = () => setVisible(document.visibilityState === "visible");
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}

/**
 * Subscribes to one named event on a server-sent events stream.
 *
 * The browser's EventSource reconnects on its own after a network drop. It does
 * not after an error answer: a 502 or 503 from the host's proxy while the server
 * restarts closes it for good. So this hook opens a new stream itself, a few
 * seconds later, whenever it finds the old one closed. It waits longer after each failure.
 *
 * The server does not replay events, so anything published while the stream was
 * down is lost. `onOpen` runs every time a stream opens (the first time and after
 * every reconnect); callers use it to reload their data and catch up.
 *
 * The stream is open only while the tab is on screen. A browser allows six
 * connections to one server, and every open stream holds one for as long as it
 * lives. With the console and a few customer chats open in background tabs,
 * all six would be taken and no button in any tab would get an answer.
 * When the tab comes back the stream reopens and `onOpen` runs again.
 *
 * Pass `url = null` to stay disconnected (mock mode, or no conversation chosen).
 * Returns true while the stream is open.
 */
export function useEventSource<T>(
  url: string | null,
  eventName: string,
  onEvent: (data: T) => void,
  onOpen?: () => void,
): boolean {
  const [connected, setConnected] = useState(false);
  const visible = usePageVisible();
  // Adding one to this number makes the effect below run again, which opens a new stream.
  const [reopenCount, setReopenCount] = useState(0);
  const failures = useRef(0); // in a row; a stream that opens sets it back to zero

  // Keep the latest handlers in refs so a new function on every render
  // does not close and reopen the stream.
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const openHandler = useRef(onOpen);
  openHandler.current = onOpen;

  useEffect(() => {
    if (!url || !visible) return;
    const source = new EventSource(url);
    let reopenTimer: number | null = null;

    const listener = (event: MessageEvent) => {
      try {
        handler.current(JSON.parse(event.data) as T);
      } catch {
        // Ignore anything that is not JSON (keep-alive pings, for example).
      }
    };

    source.addEventListener(eventName, listener);
    source.onopen = () => {
      failures.current = 0;
      setConnected(true);
      openHandler.current?.();
    };
    source.onerror = () => {
      setConnected(false);
      // CONNECTING here means the browser is already retrying, so leave it alone.
      // CLOSED means it has given up, and only a new EventSource can connect again.
      if (source.readyState === EventSource.CLOSED && reopenTimer === null) {
        const wait = Math.min(REOPEN_AFTER_MS * 2 ** failures.current, REOPEN_AT_MOST_MS);
        failures.current += 1;
        reopenTimer = window.setTimeout(() => setReopenCount((count) => count + 1), wait);
      }
    };

    return () => {
      // Without this a timer from a stream we are leaving would open one more stream later.
      if (reopenTimer !== null) window.clearTimeout(reopenTimer);
      source.removeEventListener(eventName, listener);
      source.close();
      setConnected(false);
    };
  }, [url, eventName, visible, reopenCount]);

  return connected;
}
