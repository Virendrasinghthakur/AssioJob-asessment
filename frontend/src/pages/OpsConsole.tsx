import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { IS_MOCK, eventsUrl, listConversations, type ListFilters } from "../api";
import { useEventSource } from "../useEventSource";
import { ConversationDetail } from "../components/ConversationDetail";
import { ConversationList } from "../components/ConversationList";
import { MetricsPanel } from "../components/MetricsPanel";
import { usePageTitle } from "../usePageTitle";
import { useStoredFlag } from "../useStoredFlag";
import { SimulateNdr } from "../components/SimulateNdr";

/** Shortest time between two reloads of the list and the metrics caused by live events. */
const REFRESH_GAP_MS = 1000;

/** Returns `value` after it has stopped changing for `ms`, so typing in a filter does not fire a request per key. */
function useDebounced<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return settled;
}

export default function OpsConsole() {
  usePageTitle("Dellivery NDR desk");
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState<ListFilters>({ page: 1, per_page: 20 });
  const debouncedFilters = useDebounced(filters, 300);

  // The selected conversation lives in the URL (?c=...) so a link to it can be shared on the desk.
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedId = searchParams.get("c");
  const detailPanel = useRef<HTMLDivElement>(null);
  const select = (id: string) => {
    setSearchParams({ c: id });
    // On small screens the conversation is below the list, so bring it into view.
    if (window.matchMedia("(max-width: 1023px)").matches) detailPanel.current?.scrollIntoView({ behavior: "smooth" });
  };

  const [listCollapsed, toggleList] = useStoredFlag("list-collapsed", false);

  // A donut slice filters the list; clicking the active one again removes the filter.
  const filterBy = (key: "outcome" | "reason_code", value: string) => {
    setFilters({ ...filters, view: undefined, [key]: filters[key] === value ? undefined : value, page: 1 });
    if (listCollapsed) toggleList(); // the result must be visible
  };

  const list = useQuery({
    queryKey: ["conversations", debouncedFilters],
    queryFn: () => listConversations(debouncedFilters),
    placeholderData: keepPreviousData, // keep the old page on screen while the next one loads
    refetchInterval: 30_000, // safety net in case the event stream drops
  });

  // Reloads the list and the metrics, but never while a reload is still running.
  // While the server ingests a backlog it reports dozens of new conversations a minute.
  // A reload per event would cancel the reload before it, and on a slow connection
  // the list would never finish loading.
  const refreshTimer = useRef<number | null>(null);
  const refreshListAndMetrics = () => {
    refreshTimer.current = null;
    const running = queryClient.isFetching({ queryKey: ["conversations"] }) + queryClient.isFetching({ queryKey: ["metrics"] });
    if (running > 0) {
      refreshTimer.current = window.setTimeout(refreshListAndMetrics, REFRESH_GAP_MS); // look again shortly
      return;
    }
    queryClient.invalidateQueries({ queryKey: ["conversations"] });
    queryClient.invalidateQueries({ queryKey: ["metrics"] });
  };
  // Stop a waiting timer when the page is left.
  useEffect(() => () => {
    if (refreshTimer.current !== null) window.clearTimeout(refreshTimer.current);
  }, []);

  // Asks for one reload of the list and the metrics, however many times it is called within the gap.
  const scheduleRefresh = () => {
    if (refreshTimer.current === null) refreshTimer.current = window.setTimeout(refreshListAndMetrics, REFRESH_GAP_MS);
  };

  // Live updates: the server names the conversation that changed; refetch what could show it.
  const live = useEventSource<{ id: string }>(
    eventsUrl("/api/ops/events"),
    "conversation",
    ({ id }) => {
      // The open conversation reloads at once (events for other conversations match no query).
      queryClient.invalidateQueries({ queryKey: ["conversation", id] });
      // The list and the metrics reload once for a burst of events.
      scheduleRefresh();
    },
    // The stream has just opened or reopened. The server does not replay what happened while
    // it was down, so reload everything an event could have changed. ["conversation"] without
    // an id matches the open conversation, whichever one it is.
    () => {
      queryClient.invalidateQueries({ queryKey: ["conversation"] });
      scheduleRefresh();
    },
  );

  const onSimulated = (id: string) => {
    queryClient.invalidateQueries({ queryKey: ["conversations"] });
    queryClient.invalidateQueries({ queryKey: ["metrics"] });
    select(id);
  };

  return (
    <div className="mx-auto flex min-h-full max-w-[1800px] flex-col gap-3 p-3 lg:h-full">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <h1 className="text-xl font-semibold text-slate-900">Dellivery NDR desk</h1>
          <span className="flex items-center gap-1.5 text-xs text-slate-600" title="Live updates from the server">
            <span className={`h-2 w-2 rounded-full ${live ? "bg-emerald-500" : "bg-slate-400"}`} />
            {IS_MOCK ? "Sample data (mock mode)" : live ? "Live" : "Reconnecting…"}
          </span>
          <Link to="/brands" className="text-sm font-medium text-teal-800 underline underline-offset-2">
            Brand settings
          </Link>
        </div>
        <SimulateNdr onCreated={onSimulated} />
      </header>

      <MetricsPanel filters={filters} onFilter={filterBy} />

      {/* From lg up the two panels fill the rest of the screen and scroll on their own; below that they stack. */}
      <main
        className={`grid min-h-0 flex-1 grid-cols-1 gap-3 max-lg:auto-rows-max ${
          listCollapsed ? "lg:grid-cols-[3rem_minmax(0,1fr)]" : "lg:grid-cols-[22rem_minmax(0,1fr)] xl:grid-cols-[24rem_minmax(0,1fr)]"
        }`}
      >
        <ConversationList
          query={list} filters={filters} onFiltersChange={setFilters} selectedId={selectedId} onSelect={select}
          collapsed={listCollapsed} onToggle={toggleList}
        />
        <div ref={detailPanel} className="flex min-h-0 min-w-0 flex-col">
          <ConversationDetail conversationId={selectedId} />
        </div>
      </main>
    </div>
  );
}
