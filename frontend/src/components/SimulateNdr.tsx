import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation } from "@tanstack/react-query";
import { LANGUAGES, REASON_CODES, simulateNdr, type Language, type ReasonCode } from "../api";
import { humanise, languageLabel } from "../format";

const SELECT = "rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm text-slate-800";

/** Creates a sandbox NDR and shows a link to the customer's chat. This is how a demo starts. */
export function SimulateNdr({ onCreated }: { onCreated: (conversationId: string) => void }) {
  const [reason, setReason] = useState<ReasonCode>("CUSTOMER_NOT_REACHABLE");
  const [language, setLanguage] = useState<Language>("en");

  const simulate = useMutation({
    mutationFn: () => simulateNdr(reason, language),
    onSuccess: (result) => onCreated(result.conversation_id),
  });

  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-sm font-medium text-slate-600">Simulate NDR</span>
      <select aria-label="Reason code" className={SELECT} value={reason} onChange={(e) => setReason(e.target.value as ReasonCode)}>
        {REASON_CODES.map((code) => (
          <option key={code} value={code}>{humanise(code)}</option>
        ))}
      </select>
      <select aria-label="Customer language" className={SELECT} value={language} onChange={(e) => setLanguage(e.target.value as Language)}>
        {/* The TMS has no "hinglish" preference; customers simply reply in it. */}
        {LANGUAGES.filter((code) => code !== "hinglish").map((code) => (
          <option key={code} value={code}>{languageLabel(code)}</option>
        ))}
      </select>
      <button
        onClick={() => simulate.mutate()}
        disabled={simulate.isPending}
        className="rounded-md bg-teal-700 px-3 py-1.5 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-60"
      >
        {simulate.isPending ? "Creating…" : "Create"}
      </button>
      {simulate.data && (
        <Link
          to={`/chat/${simulate.data.conversation_id}`}
          target="_blank"
          rel="noreferrer"
          className="text-sm font-medium text-teal-800 underline underline-offset-2"
        >
          Open customer chat for {simulate.data.awb} ↗
        </Link>
      )}
      {simulate.isError && <span className="text-sm text-rose-700">Failed: {simulate.error.message}</span>}
    </div>
  );
}
