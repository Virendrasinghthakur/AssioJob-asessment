import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query";
import { IS_MOCK, eventsUrl, listConversations, type ListFilters } from "../api";
import { useEventSource } from "../useEventSource";
import { ConversationDetail } from "../components/ConversationDetail";
import { ConversationList } from "../components/ConversationList";
import { MetricsPanel } from "../components/MetricsPanel";
import { SimulateNdr } from "../components/SimulateNdr";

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
  const queryClient = useQueryClient();
  const [filters, setFilters] = useState<ListFilters>({ page: 1, per_page: 20 });
  const debouncedFilters = useDebounced(filters, 300);

  // The selected conversation lives in the URL (?c=...) so a link to it can be shared on the desk.
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedId = searchParams.get("c");
  const select = (id: string) => setSearchParams({ c: id });

  const list = useQuery({
    queryKey: ["conversations", debouncedFilters],
    queryFn: () => listConversations(debouncedFilters),
    placeholderData: keepPreviousData, // keep the old page on screen while the next one loads
    refetchInterval: 30_000, // safety net in case the event stream drops
  });

  // Live updates: the server names the conversation that changed; refetch what could show it.
  const live = useEventSource<{ id: string }>(eventsUrl("/api/ops/events"), "conversation", ({ id }) => {
    queryClient.invalidateQueries({ queryKey: ["conversations"] });
    queryClient.invalidateQueries({ queryKey: ["metrics"] });
    queryClient.invalidateQueries({ queryKey: ["conversation", id] });
  });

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
        </div>
        <SimulateNdr onCreated={onSimulated} />
      </header>

      <MetricsPanel />

      {/* From lg up the two panels fill the rest of the screen and scroll on their own; below that they stack. */}
      <main className="grid min-h-0 flex-1 grid-cols-1 gap-3 lg:grid-cols-[22rem_minmax(0,1fr)] xl:grid-cols-[24rem_minmax(0,1fr)]">
        <ConversationList query={list} filters={filters} onFiltersChange={setFilters} selectedId={selectedId} onSelect={select} />
        <ConversationDetail conversationId={selectedId} />
      </main>
    </div>
  );
}
