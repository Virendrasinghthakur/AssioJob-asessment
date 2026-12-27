// One rule for VITE_API_BASE, used in two places: vite.config.ts (stops the build) and
// main.tsx (shows a message, should such a build ever be served anyway).

/** Why this address cannot be used by a public site, or null when it is fine. */
export function apiBaseProblem(value: string | undefined): string | null {
  const base = (value ?? "").trim();
  if (!base) return "VITE_API_BASE is not set.";
  // Sample data on the live site would look like real customers.
  if (base === "mock") return 'VITE_API_BASE is "mock" (sample data), which is only for development.';
  let url: URL;
  try {
    url = new URL(base);
  } catch {
    return `VITE_API_BASE is not a full web address: ${base}`;
  }
  // localhost would be the visitor's own computer, not our server.
  if (["localhost", "127.0.0.1", "0.0.0.0", "[::1]"].includes(url.hostname)) {
    return `VITE_API_BASE points at this computer (${base}), which visitors cannot reach.`;
  }
  // Browsers block calls from an https page to an http address.
  if (url.protocol !== "https:") return `VITE_API_BASE must start with https:// (it is ${base}).`;
  return null;
}
