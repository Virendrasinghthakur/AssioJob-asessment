// Small display helpers shared by both pages.

const LANGUAGE_LABELS: Record<string, string> = {
  en: "English",
  hinglish: "Hinglish",
  hi: "Hindi",
  ta: "Tamil",
};

/** "CUSTOMER_NOT_REACHABLE" -> "Customer not reachable", "handed_to_ops" -> "Handed to ops". */
export function humanise(code: string): string {
  const words = code.replace(/[_-]+/g, " ").toLowerCase();
  const sentence = words.charAt(0).toUpperCase() + words.slice(1);
  return sentence.replace(/\b(rto|tms|ndr|cod)\b/gi, (word) => word.toUpperCase());
}

export function languageLabel(code: string): string {
  return LANGUAGE_LABELS[code] ?? code;
}

/** "just now", "5 min ago", "3 h ago", "2 d ago". */
export function relativeTime(iso: string | null): string {
  if (!iso) return "";
  const minutes = Math.floor((Date.now() - new Date(iso).getTime()) / 60_000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.floor(hours / 24)} d ago`;
}

/** Local clock time, e.g. "14:05". */
export function clockTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** Local date and time, e.g. "23 Dec, 14:05". */
export function dateTime(iso: string): string {
  return new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

/** Minutes as "45 min" or "1 h 20 min". */
export function duration(minutes: number): string {
  const rounded = Math.round(minutes);
  if (rounded < 60) return `${rounded} min`;
  const rest = rounded % 60;
  return rest ? `${Math.floor(rounded / 60)} h ${rest} min` : `${Math.floor(rounded / 60)} h`;
}

export function rupees(amount: number): string {
  return `₹${amount.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;
}
