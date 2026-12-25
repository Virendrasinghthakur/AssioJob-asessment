import { useEffect, useRef, useState } from "react";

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
 * The browser's EventSource reconnects on its own after a drop, so this hook
 * only opens the stream, parses each event's JSON and closes on unmount.
 *
 * The stream is open only while the tab is on screen. A browser allows six
 * connections to one server, and every open stream holds one for as long as it
 * lives. With the console and a few customer chats open in background tabs,
 * all six would be taken and no button in any tab would get an answer.
 * When the tab comes back the stream reopens, and the queries reload what was
 * missed (`refetchOnWindowFocus` in main.tsx).
 *
 * Pass `url = null` to stay disconnected (mock mode, or no conversation chosen).
 * Returns true while the stream is open.
 */
export function useEventSource<T>(url: string | null, eventName: string, onEvent: (data: T) => void): boolean {
  const [connected, setConnected] = useState(false);
  const visible = usePageVisible();

  // Keep the latest handler in a ref so a new function on every render
  // does not close and reopen the stream.
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    if (!url || !visible) return;
    const source = new EventSource(url);

    const listener = (event: MessageEvent) => {
      try {
        handler.current(JSON.parse(event.data) as T);
      } catch {
        // Ignore anything that is not JSON (keep-alive pings, for example).
      }
    };

    source.addEventListener(eventName, listener);
    source.onopen = () => setConnected(true);
    source.onerror = () => setConnected(false);

    return () => {
      source.removeEventListener(eventName, listener);
      source.close();
      setConnected(false);
    };
  }, [url, eventName, visible]);

  return connected;
}
