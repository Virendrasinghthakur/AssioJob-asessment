import { LANGUAGES, REASON_CODES, STATES, type ConversationList as ListData, type ConversationSummary, type ListFilters } from "../api";
import { humanise, languageLabel, relativeTime } from "../format";
import { PanelStatus } from "./PanelStatus";
import { PlainBadge, StateBadge, TakeoverBadge } from "./StateBadge";

const INPUT = "w-full rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800 placeholder:text-slate-400";

/** A conversation needs a person when the agent gave up on it or someone on the desk already owns it. */
export function needsHuman(c: ConversationSummary): boolean {
  return c.state === "handed_to_ops" || c.human_takeover;
}

function Filters({ filters, onChange }: { filters: ListFilters; onChange: (next: ListFilters) => void }) {
  // Any filter change goes back to page 1.
  const set = (key: keyof ListFilters, value: string) => onChange({ ...filters, [key]: value, page: 1 });
  const active = Boolean(filters.state || filters.reason_code || filters.language || filters.brand || filters.q);

  return (
    <div className="space-y-2 border-b border-slate-200 p-3">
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
        <button className="text-xs font-medium text-teal-800 underline underline-offset-2" onClick={() => onChange({ page: 1, per_page: filters.per_page })}>
          Clear filters
        </button>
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
}

export function ConversationList({ query, filters, onFiltersChange, selectedId, onSelect }: Props) {
  const list = query.data;
  const page = filters.page ?? 1;
  const lastPage = list ? Math.max(1, Math.ceil(list.total / list.per_page)) : 1;

  return (
    <section className="flex min-h-0 flex-col rounded-lg border border-slate-200 bg-white" aria-label="Conversations">
      <Filters filters={filters} onChange={onFiltersChange} />

      {/* Capped height while the panels are stacked (tablet), so the selected conversation stays within reach. */}
      <div className="max-h-[26rem] min-h-48 flex-1 overflow-y-auto lg:max-h-none">
        {!list && <PanelStatus query={query} what="conversations" />}
        {list && list.data.length === 0 && (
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
