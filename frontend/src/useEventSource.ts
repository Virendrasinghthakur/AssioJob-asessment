import { useEffect, useRef, useState } from "react";

/**
 * Subscribes to one named event on a server-sent events stream.
 * The browser's EventSource reconnects on its own after a drop, so this hook
 * only opens the stream, parses each event's JSON and closes on unmount.
 *
 * Pass `url = null` to stay disconnected (mock mode, or no conversation chosen).
 * Returns true while the stream is open.
 */
export function useEventSource<T>(url: string | null, eventName: string, onEvent: (data: T) => void): boolean {
  const [connected, setConnected] = useState(false);

  // Keep the latest handler in a ref so a new function on every render
  // does not close and reopen the stream.
  const handler = useRef(onEvent);
  handler.current = onEvent;

  useEffect(() => {
    if (!url) return;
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
  }, [url, eventName]);

  return connected;
}
