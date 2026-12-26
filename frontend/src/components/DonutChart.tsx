import { useState } from "react";
import { humanise } from "../format";

export interface Slice {
  key: string;
  colour: string;
}

const OTHER: Slice = { key: "other", colour: "#64748b" };
const RADIUS = 40;
const GAP = 0.9; // white space between slices, in percent of the ring

/**
 * One whole split into parts. `slices` fixes the order and the colour of every key, so a
 * colour always means the same thing. Keys it does not list are added up as "Other".
 * The legend carries the exact numbers, because small slices cannot be read off a ring;
 * clicking a legend row or a slice filters the conversation list.
 */
export function DonutChart({ title, counts, slices, selected, onSelect }: {
  title: string;
  counts: Record<string, number>;
  slices: Slice[];
  selected?: string;
  onSelect: (key: string) => void;
}) {
  const [hovered, setHovered] = useState<string | null>(null);

  const known = new Set(slices.map((s) => s.key));
  const other = Object.entries(counts).reduce((sum, [key, count]) => (known.has(key) ? sum : sum + count), 0);
  const total = Object.values(counts).reduce((sum, count) => sum + count, 0);

  let start = 0;
  const parts = [...slices.map((s) => ({ ...s, count: counts[s.key] ?? 0 })), { ...OTHER, count: other }]
    .filter((part) => part.count > 0)
    .map((part) => {
      const share = (part.count / total) * 100;
      const placed = { ...part, share, start };
      start += share;
      return placed;
    });

  const focus = parts.find((p) => p.key === (hovered ?? selected));
  const percent = (share: number) => (share < 1 ? "<1%" : `${Math.round(share)}%`);

  return (
    <section className="rounded-lg border border-slate-200 bg-white px-3 py-2" aria-label={title}>
      <h2 className="text-xs font-medium text-slate-500">{title}</h2>
      {total === 0 ? (
        <p className="mt-2 text-sm text-slate-500">No data yet</p>
      ) : (
        <div className="mt-1 flex items-center gap-3">
          <div className="relative h-24 w-24 shrink-0">
            <svg viewBox="0 0 100 100" className="h-full w-full -rotate-90" aria-hidden>
              {parts.map((part) => {
                // A slice below half a percent is drawn as a hairline, so it does not disappear.
                const length = parts.length === 1 ? 100 : Math.max(part.share - GAP, 0.5);
                return (
                  <circle
                    key={part.key}
                    cx="50" cy="50" r={RADIUS} fill="none" pathLength={100}
                    stroke={part.colour}
                    strokeWidth={focus?.key === part.key ? 17 : 14}
                    strokeDasharray={`${length} ${100 - length}`}
                    strokeDashoffset={-part.start}
                    className={part.key === OTHER.key ? "" : "cursor-pointer"}
                    onMouseEnter={() => setHovered(part.key)}
                    onMouseLeave={() => setHovered(null)}
                    onClick={() => part.key !== OTHER.key && onSelect(part.key)}
                  />
                );
              })}
            </svg>
            <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center leading-tight">
              <span className="text-base font-semibold tabular-nums text-slate-900">{focus ? focus.count : total}</span>
              <span className="text-[11px] text-slate-500">{focus ? percent(focus.share) : "total"}</span>
            </div>
          </div>
          <ul className="min-w-0 flex-1 columns-1 gap-x-3 sm:columns-2 xl:columns-1 2xl:columns-2">
            {parts.map((part) => (
              <li key={part.key} className="break-inside-avoid">
                <button
                  type="button"
                  disabled={part.key === OTHER.key}
                  aria-pressed={selected === part.key}
                  title={`${humanise(part.key)}: ${part.count} (${percent(part.share)})`}
                  onClick={() => onSelect(part.key)}
                  onMouseEnter={() => setHovered(part.key)}
                  onMouseLeave={() => setHovered(null)}
                  onFocus={() => setHovered(part.key)}
                  onBlur={() => setHovered(null)}
                  className={`flex w-full items-center gap-1.5 rounded px-1 text-left text-xs leading-[1.125rem] enabled:hover:bg-slate-100 ${selected === part.key ? "bg-teal-50 font-semibold" : ""}`}
                >
                  <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: part.colour }} />
                  <span className="min-w-0 flex-1 truncate text-slate-700">{humanise(part.key)}</span>
                  <span className="tabular-nums text-slate-900">{part.count}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
