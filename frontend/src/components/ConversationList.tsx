import { useEffect } from "react";
import { LANGUAGES, REASON_CODES, STATES, type ConversationList as ListData, type ConversationSummary, type ListFilters, type ListView } from "../api";
import { humanise, languageLabel, relativeTime } from "../format";
import { CollapseButton } from "./CollapseButton";
import { PanelStatus } from "./PanelStatus";
import { PlainBadge, StateBadge, TakeoverBadge } from "./StateBadge";

const TABS: { view: ListView | undefined; label: string }[] = [
  { view: undefined, label: "All" },
  { view: "needs_person", label: "Needs a person" },
  { view: "in_progress", label: "In progress" },
  { view: "rescued", label: "Rescued" },
];

const INPUT = "w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800 placeholder:text-slate-400";

/**
 * A conversation needs a person when the agent gave up on it or someone on the desk already owns it.
 * Never after an opt-out: nobody may write to that customer. The server's "Needs a person" tab agrees.
 */
export function needsHuman(c: ConversationSummary): boolean {
  return !c.opted_out && (c.state === "handed_to_ops" || c.human_takeover);
}

function Filters({ filters, onChange }: { filters: ListFilters; onChange: (next: ListFilters) => void }) {
  // Any filter change goes back to page 1.
  const set = (key: keyof ListFilters, value: string) => onChange({ ...filters, [key]: value, page: 1 });
  const active = Boolean(filters.state || filters.reason_code || filters.language || filters.brand || filters.q || filters.outcome);

  return (
    <div className="space-y-2 border-b border-slate-200 p-3">
      <div className="flex gap-1 rounded-md bg-slate-100 p-1" role="group" aria-label="Show">
        {TABS.map((tab) => (
          <button
            key={tab.label}
            aria-pressed={filters.view === tab.view}
            onClick={() => onChange({ ...filters, view: tab.view, page: 1 })}
            className={`flex-auto whitespace-nowrap rounded px-1.5 py-1 text-xs font-medium ${filters.view === tab.view ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"}`}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <input
        type="search"
        aria-label="Search"
        placeholder="Search name, AWB, city…"
        className={INPUT}
        value={filters.q ?? ""}
        onChange={(e) => set("q", e.target.value)}
      />
      <div className="grid grid-cols-2 gap-2">
        <select aria-label="State" className={INPUT} value={filters.state ?? ""} onChange={(e) => set("state", e.target.value)}>
          <option value="">All states</option>
          {STATES.map((s) => <option key={s} value={s}>{humanise(s)}</option>)}
        </select>
        <select aria-label="Reason" className={INPUT} value={filters.reason_code ?? ""} onChange={(e) => set("reason_code", e.target.value)}>
          <option value="">All reasons</option>
          {REASON_CODES.map((r) => <option key={r} value={r}>{humanise(r)}</option>)}
        </select>
        <select aria-label="Language" className={INPUT} value={filters.language ?? ""} onChange={(e) => set("language", e.target.value)}>
          <option value="">All languages</option>
          {LANGUAGES.map((l) => <option key={l} value={l}>{languageLabel(l)}</option>)}
        </select>
        <input
          aria-label="Brand"
          placeholder="Brand"
          className={INPUT}
          value={filters.brand ?? ""}
          onChange={(e) => set("brand", e.target.value)}
        />
      </div>
      {active && (
        <div className="flex items-center justify-between gap-2 text-xs">
          <button
            className="font-medium text-teal-800 underline underline-offset-2"
            onClick={() => onChange({ view: filters.view, page: 1, per_page: filters.per_page })}
          >
            Clear filters
          </button>
          {/* The outcome is chosen on the donut chart, so say here that it is active. */}
          {filters.outcome && <span className="text-slate-600">Outcome: {humanise(filters.outcome)}</span>}
        </div>
      )}
    </div>
  );
}

function Row({ c, selected, onSelect }: { c: ConversationSummary; selected: boolean; onSelect: () => void }) {
  const flagged = needsHuman(c);
  return (
    <li>
      <button
        onClick={onSelect}
        aria-current={selected}
        className={`block w-full border-l-4 px-3 py-2.5 text-left hover:bg-slate-50 ${flagged ? "border-l-rose-500" : "border-l-transparent"} ${selected ? "bg-teal-50 hover:bg-teal-50" : ""}`}
      >
        <div className="flex items-baseline justify-between gap-2">
          <span className="truncate font-medium text-slate-900">{c.customer_name}</span>
          <span className="shrink-0 text-xs text-slate-500">{relativeTime(c.last_message_at ?? c.created_at)}</span>
        </div>
        <div className="mt-0.5 truncate text-xs text-slate-500">
          {c.customer_phone_masked} · {c.brand} · {humanise(c.reason_code)}
        </div>
        <div className="mt-1 truncate text-sm text-slate-700">{c.last_message ?? "No messages yet"}</div>
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          <StateBadge state={c.state} />
          {c.human_takeover && <TakeoverBadge />}
          <PlainBadge>{languageLabel(c.language)}</PlainBadge>
          {flagged && <span className="text-xs font-semibold text-rose-700">Needs a person</span>}
        </div>
      </button>
    </li>
  );
}

interface QueryLike {
  data: ListData | undefined;
  isPending: boolean;
  isError: boolean;
  isFetching: boolean;
  error: unknown;
  failureCount: number;
  refetch: () => unknown;
}

interface Props {
  query: QueryLike;
  filters: ListFilters;
  onFiltersChange: (next: ListFilters) => void;
  selectedId: string | null;
  onSelect: (id: string) => void;
  collapsed: boolean;
  onToggle: () => void;
}

export function ConversationList({ query, filters, onFiltersChange, selectedId, onSelect, collapsed, onToggle }: Props) {
  const list = query.data;
  const page = filters.page ?? 1;
  const lastPage = list ? Math.max(1, Math.ceil(list.total / list.per_page)) : 1;

  // Live updates can shrink the list while someone is on a late page (page 5 of what is now 3).
  // That page is then empty, so go to the last page that still exists.
  const pastTheEnd = list !== undefined && page > lastPage;
  useEffect(() => {
    if (pastTheEnd) onFiltersChange({ ...filters, page: lastPage });
    // Deliberately not listing `filters` and `onFiltersChange`: only the page numbers decide this,
    // and a new filter always starts on page 1, which is never past the end.
  }, [pastTheEnd, lastPage]);

  if (collapsed) {
    return (
      <section className="flex items-center gap-3 rounded-lg border border-slate-200 bg-white p-2 lg:flex-col" aria-label="Conversations">
        <CollapseButton collapsed onToggle={onToggle} what="conversation list" points="left" />
        <h2 className="text-sm font-semibold text-slate-700 lg:[writing-mode:vertical-rl]">Conversations</h2>
      </section>
    );
  }

  return (
    <section className="flex min-h-0 flex-col rounded-lg border border-slate-200 bg-white" aria-label="Conversations">
      <div className="flex items-center justify-between px-3 pt-2">
        <h2 className="text-sm font-semibold text-slate-800">Conversations</h2>
        <CollapseButton collapsed={false} onToggle={onToggle} what="conversation list" points="left" />
      </div>
      <Filters filters={filters} onChange={onFiltersChange} />

      {/* Capped height while the panels are stacked (tablet), so the selected conversation stays within reach. */}
      <div className="no-scrollbar max-h-[26rem] min-h-48 flex-1 overflow-y-auto lg:max-h-none">
        {!list && <PanelStatus query={query} what="conversations" />}
        {/* Not for a page past the end (list.page is the page the server answered for): we are moving back from it. */}
        {list && list.data.length === 0 && list.page <= lastPage && (
          <p className="p-6 text-center text-sm text-slate-500">No conversations match these filters.</p>
        )}
        {list && (
          <ul className="divide-y divide-slate-100">
            {list.data.map((c) => (
              <Row key={c.id} c={c} selected={c.id === selectedId} onSelect={() => onSelect(c.id)} />
            ))}
          </ul>
        )}
      </div>

      {list && (
        <div className="flex items-center justify-between border-t border-slate-200 px-3 py-2 text-sm text-slate-600">
          <span>
            {list.total} total{query.isFetching ? " · refreshing…" : ""}
          </span>
          <span className="flex items-center gap-2">
            <button
              className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40"
              disabled={page <= 1}
              onClick={() => onFiltersChange({ ...filters, page: page - 1 })}
            >
              Previous
            </button>
            <span className="tabular-nums">{page} / {lastPage}</span>
            <button
              className="rounded border border-slate-300 px-2 py-0.5 disabled:opacity-40"
              disabled={page >= lastPage}
              onClick={() => onFiltersChange({ ...filters, page: page + 1 })}
            >
              Next
            </button>
          </span>
        </div>
      )}
    </section>
  );
}
