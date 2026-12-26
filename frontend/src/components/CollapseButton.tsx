import { useEffect, useRef } from "react";

// Folding a panel replaces its button with another one. Remembering what was just clicked
// lets the new button take the keyboard focus, which would otherwise be lost.
let justToggled: string | null = null;

/** The small arrow that folds a panel away. `points` is where the arrow points when the panel is open. */
export function CollapseButton({ collapsed, onToggle, what, points }: {
  collapsed: boolean;
  onToggle: () => void;
  what: string;
  points: "up" | "left" | "right";
}) {
  const label = `${collapsed ? "Show" : "Hide"} ${what}`;
  const turn = { up: 0, right: 90, left: -90 }[points] + (collapsed ? 180 : 0);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (justToggled === what) button.current?.focus({ preventScroll: true });
    justToggled = null;
  }, [what]);

  return (
    <button
      ref={button}
      type="button"
      onClick={() => {
        justToggled = what;
        onToggle();
      }}
      aria-expanded={!collapsed}
      aria-label={label}
      title={label}
      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-slate-300 bg-white text-slate-600 hover:bg-slate-50"
    >
      <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ transform: `rotate(${turn}deg)` }} aria-hidden>
        <path d="M5 12.5 10 7.5l5 5" />
      </svg>
    </button>
  );
}
