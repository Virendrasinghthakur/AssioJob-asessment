import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BRAND_ACTIONS,
  DEFAULT_BRAND_SETTINGS,
  LANGUAGES,
  TONES,
  listBrandConfigs,
  listBrands,
  saveBrandConfig,
  type BrandConfig,
  type Tone,
} from "../api";
import { humanise, languageLabel } from "../format";
import { PanelStatus } from "../components/PanelStatus";

/** A group of tick boxes. `chosen` keeps the order of `options`. */
function Choices<T extends string>({ title, hint, options, chosen, label, onChange }: {
  title: string;
  hint: string;
  options: T[];
  chosen: T[];
  label: (option: T) => string;
  onChange: (next: T[]) => void;
}) {
  const toggle = (option: T) =>
    onChange(options.filter((o) => (o === option ? !chosen.includes(o) : chosen.includes(o))));
  return (
    <fieldset>
      <legend className="text-sm font-medium text-slate-800">{title}</legend>
      <p className="text-xs text-slate-500">{hint}</p>
      <div className="mt-1.5 flex flex-wrap gap-x-5 gap-y-1.5">
        {options.map((option) => (
          <label key={option} className="flex items-center gap-2 text-sm text-slate-800">
            <input type="checkbox" className="h-4 w-4 accent-teal-700" checked={chosen.includes(option)} onChange={() => toggle(option)} />
            {label(option)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

/** The form for one brand. It starts from the saved settings, or from the defaults. */
function BrandForm({ initial }: { initial: BrandConfig }) {
  const queryClient = useQueryClient();
  const [tone, setTone] = useState(initial.tone);
  const [actions, setActions] = useState(initial.allowed_actions);
  const [languages, setLanguages] = useState(initial.languages);

  const save = useMutation({
    mutationFn: () => saveBrandConfig(initial.brand, { tone, allowed_actions: actions, languages }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["brand-config"] }),
  });
  // Any edit clears "Saved", so it never stands next to unsaved changes.
  const edit = <T,>(set: (value: T) => void) => (value: T) => {
    save.reset();
    set(value);
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (languages.length > 0 && !save.isPending) save.mutate();
  };

  return (
    <form onSubmit={submit} className="p-4">
      {/* Locked while saving, so an edit cannot slip in and look saved. */}
      <fieldset disabled={save.isPending} className="space-y-5">
        <h2 className="text-lg font-semibold text-slate-900">{initial.brand}</h2>
        <label className="block text-sm font-medium text-slate-800">
          Tone
          <span className="block text-xs font-normal text-slate-500">Friendly greets by first name, formal by full name.</span>
          <select
            className="mt-1.5 rounded-md border border-slate-300 bg-white px-2 py-1.5 text-sm font-normal"
            value={tone}
            onChange={(e) => edit(setTone)(e.target.value as Tone)}
          >
            {TONES.map((t) => <option key={t} value={t}>{humanise(t)}</option>)}
          </select>
        </label>
        <Choices
          title="Allowed actions"
          hint="The agent will not book anything that is switched off, though its opening message may still mention it."
          options={BRAND_ACTIONS} chosen={actions} label={humanise} onChange={edit(setActions)}
        />
        <Choices
          title="Languages"
          hint="The agent replies only in these. Keep at least one."
          options={LANGUAGES} chosen={languages} label={languageLabel} onChange={edit(setLanguages)}
        />
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="submit"
            disabled={languages.length === 0}
            className="rounded-md bg-teal-700 px-4 py-2 text-sm font-medium text-white hover:bg-teal-800 disabled:opacity-40"
          >
            {save.isPending ? "Saving…" : "Save"}
          </button>
          <span role="status" className="text-sm">
            {languages.length === 0 && <span className="text-rose-700">Choose at least one language.</span>}
            {save.isSuccess && <span className="text-emerald-700">Saved. Used from the next message.</span>}
            {save.isError && <span className="text-rose-700">Not saved: {save.error.message}</span>}
          </span>
        </div>
      </fieldset>
    </form>
  );
}

export default function BrandSettings() {
  const brands = useQuery({ queryKey: ["brands"], queryFn: listBrands });
  const configs = useQuery({ queryKey: ["brand-config"], queryFn: listBrandConfigs });
  const [selected, setSelected] = useState<string | null>(null);

  const saved = new Map(configs.data?.data.map((c) => [c.brand, c]));
  // Brands with shipments, plus any brand that has settings but no shipment yet.
  const names = [...new Set([...(brands.data?.data ?? []), ...saved.keys()])];
  const waiting = brands.data ? configs : brands;

  return (
    <div className="mx-auto max-w-5xl space-y-3 p-3">
      <header className="flex flex-wrap items-baseline gap-4">
        <h1 className="text-xl font-semibold text-slate-900">Brand settings</h1>
        <Link to="/" className="text-sm font-medium text-teal-800 underline underline-offset-2">Back to the desk</Link>
      </header>

      {!brands.data || !configs.data ? (
        <div className="rounded-lg border border-slate-200 bg-white">
          <PanelStatus query={waiting} what="brand settings" />
        </div>
      ) : (
        <main className="grid gap-3 md:grid-cols-[16rem_minmax(0,1fr)]">
          <ul className="max-h-60 divide-y divide-slate-100 no-scrollbar overflow-y-auto rounded-lg border border-slate-200 bg-white md:max-h-[40rem]">
            {names.length === 0 && <li className="p-4 text-sm text-slate-500">No brands yet. They appear with the first NDR.</li>}
            {names.map((name) => (
              <li key={name}>
                <button
                  onClick={() => setSelected(name)}
                  aria-current={name === selected}
                  className={`flex w-full items-baseline justify-between gap-2 px-3 py-2.5 text-left text-sm hover:bg-slate-50 ${name === selected ? "bg-teal-50" : ""}`}
                >
                  <span className="truncate font-medium text-slate-900">{name}</span>
                  <span className="shrink-0 text-xs text-slate-500">{saved.has(name) ? "Customised" : "Default"}</span>
                </button>
              </li>
            ))}
          </ul>
          <section className="rounded-lg border border-slate-200 bg-white">
            {selected === null ? (
              <p className="p-10 text-center text-sm text-slate-500">Select a brand to change what the agent may do for it.</p>
            ) : (
              // The key gives each brand its own form, so edits never carry over to another brand.
              <BrandForm key={selected} initial={saved.get(selected) ?? { brand: selected, ...DEFAULT_BRAND_SETTINGS }} />
            )}
          </section>
        </main>
      )}
    </div>
  );
}
