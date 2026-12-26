import { useQuery } from "@tanstack/react-query";
import { getMetrics } from "../api";
import { duration, humanise, rupees } from "../format";
import { PanelStatus } from "./PanelStatus";

function MetricTile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2.5">
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className="mt-0.5 text-2xl font-semibold tabular-nums text-slate-900">{value}</div>
      {hint && <div className="text-xs text-slate-500">{hint}</div>}
    </div>
  );
}

/**
 * Horizontal bars drawn with divs: one row per key, longest bar = largest count.
 * The rows run in two columns where there is room, so the card stays short and
 * leaves the height to the conversations below.
 */
function BarBreakdown({ title, counts }: { title: string; counts: Record<string, number> }) {
  const rows = Object.entries(counts).sort((a, b) => b[1] - a[1]);
  const largest = Math.max(1, ...rows.map(([, count]) => count));
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-1.5">
      <div className="text-xs font-medium text-slate-500">{title}</div>
      {rows.length === 0 && <div className="mt-1 text-xs text-slate-400">No data yet</div>}
      <ul className="mt-1 gap-x-6 sm:columns-2 md:columns-1 lg:columns-2">
        {rows.map(([key, count]) => (
          <li key={key} className="grid break-inside-avoid grid-cols-[8.75rem_1fr_2rem] items-center gap-2 text-xs leading-[1.125rem]" title={`${humanise(key)}: ${count}`}>
            <span className="truncate text-slate-700">{humanise(key)}</span>
            <span className="h-1.5 rounded-full bg-slate-100">
              <span className="block h-1.5 rounded-full bg-teal-600" style={{ width: `${(count / largest) * 100}%` }} />
            </span>
            <span className="text-right font-medium tabular-nums text-slate-900">{count}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function MetricsPanel() {
  // Refetched by the page when the ops event stream reports a change; the interval is a safety net.
  const query = useQuery({ queryKey: ["metrics"], queryFn: getMetrics, refetchInterval: 60_000 });
  const m = query.data;

  if (!m) {
    return (
      <div className="rounded-lg border border-slate-200 bg-white">
        <PanelStatus query={query} what="metrics" />
      </div>
    );
  }

  return (
    <div className="space-y-2">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
        <MetricTile label="Contacted" value={String(m.contacted)} hint={`of ${m.total} NDRs`} />
        <MetricTile label="Resolved" value={String(m.resolved)} />
        <MetricTile label="Rescued" value={`${m.rescued_pct.toFixed(1)}%`} hint={`${m.rescued} shipments`} />
        <MetricTile
          label="Median time to resolve"
          value={m.median_minutes_to_resolve === null ? "–" : duration(m.median_minutes_to_resolve)}
        />
        <MetricTile label="Handed to ops" value={String(m.handed_to_ops)} />
        <MetricTile label="Opted out" value={String(m.opted_out)} />
        <MetricTile
          label="Cost per rescued shipment"
          value={m.cost_per_rescued_inr === null ? "–" : rupees(m.cost_per_rescued_inr)}
          hint="AI spend ÷ rescued"
        />
      </div>
      <div className="grid gap-2 md:grid-cols-2">
        <BarBreakdown title="Conversations by outcome" counts={m.by_outcome} />
        <BarBreakdown title="Conversations by NDR reason" counts={m.by_reason} />
      </div>
    </div>
  );
}
