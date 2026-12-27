import { useQuery } from "@tanstack/react-query";
import { getMetrics, type ListFilters } from "../api";
import { duration } from "../format";
import { useStoredFlag } from "../useStoredFlag";
import { CollapseButton } from "./CollapseButton";
import { DonutChart, type Slice } from "./DonutChart";
import { PanelStatus } from "./PanelStatus";

// The order matters: neighbouring colours were checked for colour-blind readers.
// "No reply" is grey on purpose: nothing happened there, so it should not stand out.
const OUTCOME_SLICES: Slice[] = [
  { key: "reattempt", colour: "#257de0" },
  { key: "address_update", colour: "#f47230" },
  { key: "prepaid", colour: "#00b894" },
  { key: "rto", colour: "#f2a600" },
  { key: "opt_out", colour: "#ee7fac" },
  { key: "close_politely", colour: "#008a17" },
  { key: "superseded", colour: "#6a4ce2" },
  { key: "no_reply", colour: "#94a3b8" },
];
const REASON_SLICES: Slice[] = [
  { key: "CUSTOMER_NOT_REACHABLE", colour: "#257de0" },
  { key: "ADDRESS_ISSUE", colour: "#f47230" },
  { key: "FUTURE_DELIVERY_REQUESTED", colour: "#00b894" },
  { key: "CUSTOMER_REFUSED", colour: "#f2a600" },
  { key: "COD_NOT_READY", colour: "#ee7fac" },
];

interface TileProps {
  label: string;
  value: string;
  hint?: string;
  /** How the number is worked out, shown when the pointer rests on the tile. */
  explain?: string;
  wide?: boolean;
}

function MetricTile({ label, value, hint, explain, wide = false }: TileProps) {
  return (
    <div title={explain} className={`flex flex-col justify-center rounded-lg border border-slate-200 bg-white px-3 py-1.5 ${wide ? "col-span-2" : ""}`}>
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-xl font-semibold tabular-nums text-slate-900">{value}</span>
        {hint && <span className="text-xs text-slate-500">{hint}</span>}
      </div>
    </div>
  );
}

/** "42 min", or a dash while there is nothing to measure. */
function durationText(minutes: number | null): string {
  return minutes === null ? "–" : duration(minutes);
}

/** Always two decimals, and never a bare zero: the AI cost is real, only very small. */
function costText(cost: number | null): string {
  if (cost === null) return "–";
  return cost < 0.01 ? "Under ₹0.01" : `₹${cost.toFixed(2)}`;
}

interface Props {
  filters: ListFilters;
  /** Shows only the conversations behind a donut slice; the same slice again shows all of them. */
  onFilter: (key: "outcome" | "reason_code", value: string) => void;
}

export function MetricsPanel({ filters, onFilter }: Props) {
  // Refetched by the page when the ops event stream reports a change; the interval is a safety net.
  const query = useQuery({ queryKey: ["metrics"], queryFn: getMetrics, refetchInterval: 60_000 });
  // On a phone the numbers would fill the first screen, so they start folded there.
  const [collapsed, toggle] = useStoredFlag("metrics-collapsed", window.matchMedia("(max-width: 639px)").matches);
  const m = query.data;

  if (!m) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white">
        <PanelStatus query={query} what="metrics" />
      </div>
    );
  }

  return (
    <section aria-label="Metrics" className="space-y-2">
      <div className="flex items-center gap-3">
        <CollapseButton collapsed={collapsed} onToggle={toggle} what="metrics" points="up" />
        <h2 className="text-sm font-semibold text-slate-800">Metrics</h2>
        {collapsed && (
          <p className="min-w-0 truncate text-sm text-slate-600">
            {m.rescued} rescued ({m.rescued_pct.toFixed(1)}%) · {m.handed_to_ops} need a person
          </p>
        )}
      </div>
      {!collapsed && (
        <div className="grid gap-2 xl:grid-cols-2">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <MetricTile
              label="Contacted" value={String(m.contacted)} hint={`of ${m.chats_opened} chats`}
              explain="The customer wrote at least once, or the desk prepared an invite with the chat link. Our own opening message does not count."
            />
            <MetricTile
              label="Resolved" value={String(m.resolved)}
              explain="New slot, new address, online payment or confirmed return, agreed with the agent or recorded by the desk."
            />
            <MetricTile
              label="Rescued" value={`${m.rescued_pct.toFixed(1)}%`} hint={`${m.rescued} shipments`}
              explain="Share of contacted chats where the parcel will still be delivered: new slot, new address or online payment."
            />
            <MetricTile label="Opted out" value={String(m.opted_out)} />
            <MetricTile
              label="Median resolve time" value={durationText(m.median_minutes_to_resolve)}
              explain="From opening the chat to the customer's answer, for resolved chats."
            />
            <MetricTile
              label="Needs a person" value={String(m.handed_to_ops)}
              explain="The agent gave up, or somebody on the desk has the chat. Opted-out customers are left out."
            />
            <MetricTile
              wide label="Cost per rescued shipment" value={costText(m.cost_per_rescued_inr)} hint="target under ₹10"
              explain="Channel fee for each contacted chat plus the cost of every AI call, divided by rescued shipments."
            />
            <MetricTile
              wide label="Chat opened within 30 min of the failed attempt"
              value={m.opened_within_30_min_pct === null ? "–" : `${m.opened_within_30_min_pct.toFixed(1)}%`}
              explain="Only shipments where the courier's time is known. It shows how fast we opened the chat, not that the customer saw it."
            />
            <MetricTile
              wide label="Median time from failed attempt to chat" value={durationText(m.median_minutes_to_open)}
              explain="Only shipments where the courier's time is known. It does not prove that the customer saw the chat."
            />
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            <DonutChart
              title="Conversations by outcome" counts={m.by_outcome} slices={OUTCOME_SLICES}
              selected={filters.outcome} onSelect={(key) => onFilter("outcome", key)}
            />
            <DonutChart
              title="Conversations by NDR reason" counts={m.by_reason} slices={REASON_SLICES}
              selected={filters.reason_code} onSelect={(key) => onFilter("reason_code", key)}
            />
          </div>
        </div>
      )}
    </section>
  );
}
