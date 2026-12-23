import { isServerAsleep } from "../api";

// The parts of a TanStack Query result this component needs.
interface QueryLike {
  isPending: boolean;
  isError: boolean;
  error: unknown;
  failureCount: number;
  refetch: () => unknown;
}

/**
 * Loading and error state for a panel that has no data yet.
 * While the query is retrying (the backend may be asleep on a free host)
 * it says so instead of leaving the panel blank.
 */
export function PanelStatus({ query, what }: { query: QueryLike; what: string }) {
  if (query.isPending) {
    const waking = query.failureCount > 0;
    return (
      <div className="flex items-center justify-center gap-2 p-6 text-sm text-slate-500" role="status">
        <span className="h-3 w-3 animate-spin rounded-full border-2 border-slate-300 border-t-slate-600" />
        {waking ? `Waking the server… (attempt ${query.failureCount + 1})` : `Loading ${what}…`}
      </div>
    );
  }
  if (query.isError) {
    const message = query.error instanceof Error ? query.error.message : "Unknown error";
    return (
      <div className="p-6 text-center text-sm" role="alert">
        <p className="font-medium text-slate-800">
          {isServerAsleep(query.error) ? "The server is not responding yet." : `Could not load ${what}.`}
        </p>
        <p className="mt-1 text-slate-500">{message}</p>
        <button
          onClick={() => query.refetch()}
          className="mt-3 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Try again
        </button>
      </div>
    );
  }
  return null;
}
