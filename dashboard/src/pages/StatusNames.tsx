import { useEffect, useMemo, useState } from "react";
import { Save } from "lucide-react";
import { statusNames, type StatusOptions, type StatusSeen, type StatusWording } from "../api";
import { Empty, ErrorBox, usePoll } from "../ui";

const LANGS: { key: "en" | "hi" | "gu"; label: string }[] = [
  { key: "en", label: "English" },
  { key: "hi", label: "हिंदी" },
  { key: "gu", label: "ગુજરાતી" },
];

/** What a customer reads for each production status. PPC sends values like
 *  "QUEUED|2026-11-24T05:02:34Z|…"; the dates are dropped and the owner words each status here. */
export default function StatusNames() {
  const { data, error, reload } = usePoll(() => statusNames.get(), 0);
  const [names, setNames] = useState<Record<string, StatusWording>>({});
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [opts, setOpts] = useState<StatusOptions>(DEFAULT_OPTS);

  useEffect(() => { if (data) { setNames(data.names); setOpts(data.options ?? DEFAULT_OPTS); } }, [data]);

  // every status in the order table now, plus wording saved for statuses not in it at the moment
  const everyKey: string[] = useMemo(() => {
    const seen = (data?.seen ?? []).map((s) => s.key);
    return [...seen, ...Object.keys(names).filter((k) => !seen.includes(k))];
  }, [data, names]);
  const rows: StatusSeen[] = useMemo(() => {
    const seen = data?.seen ?? [];
    const known = new Set(seen.map((s) => s.key));
    const saved = Object.keys(names).filter((k) => !known.has(k))
      .map((k) => ({ key: k, lines: 0, example: "", default: k }));
    const all = [...seen, ...saved];
    const f = q.trim().toLowerCase();
    return f ? all.filter((r) => r.key.toLowerCase().includes(f) || Object.values(names[r.key] ?? {}).some((t) => t?.toLowerCase().includes(f))) : all;
  }, [data, names, q]);

  const dirty = JSON.stringify(names) !== JSON.stringify(data?.names ?? {}) || JSON.stringify(opts) !== JSON.stringify(data?.options ?? DEFAULT_OPTS);
  const hidden = new Set(opts.hidden ?? []);
  const setShown = (keys: string[], show: boolean) => {
    const next = new Set(hidden);
    keys.forEach((k) => (show ? next.delete(k) : next.add(k)));
    setOpts({ ...opts, hidden: [...next].sort() });
  };
  const general = (lang: "en" | "hi" | "gu") => opts.hidden_text?.[lang] || opts.hidden_text?.en || HIDDEN_DEFAULT[lang];
  const set = (key: string, lang: "en" | "hi" | "gu", text: string) =>
    setNames((n) => ({ ...n, [key]: { ...(n[key] ?? {}), [lang]: text } }));

  const save = async () => {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await statusNames.save(names, opts);
      setNames(r.names);
      if (r.options) setOpts(r.options);
      setMsg("Saved. Customers see the new wording from their next message.");
      reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  const addKey = () => {
    const k = extra.trim();
    if (!k) return;
    setNames((n) => ({ ...n, [k]: n[k] ?? {} }));
    setExtra("");
  };

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="page-title">Status wording</h1>
          <p className="text-sm text-slate-500 max-w-3xl">
            What a customer reads as their order status, in the bot's reply and in order auto-updates.
            PPC's dates are not part of the status (<span className="font-mono">QUEUED|2026-11-24…</span> is the status <span className="font-mono">QUEUED</span>) - choose below whether the date is shown beside it.
            Wording for <span className="font-mono">DONE</span> covers every <span className="font-mono">DONE|…</span> that has none of its own.
            A status left empty shows as the grey text.
          </p>
        </div>
        <button className="btn-primary shrink-0" disabled={busy || !dirty} onClick={save}><Save className="w-4 h-4" /> Save</button>
      </div>
      <ErrorBox msg={error || err} />
      {msg && <div className="text-sm text-emerald-700">{msg}</div>}
      <div className="card space-y-3">
        <div className="font-medium">How the status is shown</div>
        <div className="grid md:grid-cols-3 gap-4">
          <Choices label="Date and time from PPC" value={opts.time} onChange={(v) => setOpts({ ...opts, time: v as StatusOptions["time"] })}
            items={[["datetime", "Date and time", `Wait (since ${dateText(opts)}, 4:56 PM)`], ["date", "Date only", `Wait (since ${dateText(opts)})`],
              ["off", "No date", "Wait"], ["custom", "Write my own", "Type the line yourself, with blanks the bot fills in"]]} />
          <Choices label="An item listed more than once" value={opts.repeats} onChange={(v) => setOpts({ ...opts, repeats: v as StatusOptions["repeats"] })}
            items={[["newest", "Newest only", "One line, from the row PPC changed last (rows without a date are all shown)"],
              ["all", "Every row", "Each row of the item, one after another"]]} />
          <div className="space-y-1.5">
            <Choices label="How every date reads" value={opts.date ?? "text"} onChange={(v) => setOpts({ ...opts, date: v as StatusOptions["date"] })}
              items={[["text", "6 Dec 2026", "Day, short month, year"], ["slash", "06/12/2026", "Day/month/year"],
                ["dash", "06-12-2026", "Day-month-year"], ["custom", "Write my own", "Your own order and separators"]]} />
            {opts.date === "custom" && (
              <div className="space-y-1">
                <input className="input w-full font-mono" maxLength={40} aria-label="Your date style" value={opts.date_format ?? "{d} {mon} {yyyy}"}
                  onChange={(e) => setOpts({ ...opts, date_format: e.target.value })} />
                <div className="flex flex-wrap gap-1">
                  {DATE_BLANKS.map(([b, what]) => (
                    <button key={b} type="button" title={what} className="btn-ghost normal-case font-mono text-xs px-2 py-0.5"
                      onClick={() => setOpts({ ...opts, date_format: `${(opts.date_format ?? "{d} {mon} {yyyy}").trimEnd()} ${b}`.trim() })}>{b}</button>
                  ))}
                </div>
                <div className="text-xs text-slate-500">Reads: <b>{dateText(opts)}</b></div>
              </div>
            )}
            <div className="text-xs text-slate-500">Also used for <span className="font-mono">{"{sys.date}"}</span> in workflows.</div>
          </div>
        </div>
        {opts.time === "custom" && <OwnLine opts={opts} onChange={setOpts} wait={names.WAIT ?? {}} />}
        <div className="text-sm rounded-lg bg-slate-50 border border-slate-200 px-3 py-2">
          <span className="text-xs font-bold uppercase text-slate-500 mr-2">Customer reads</span>
          <span className="whitespace-pre-line">{example(opts, names.WAIT?.en || "Wait")}</span>
        </div>
        <div className="text-xs text-slate-500">Used in the bot's replies, in workflows and in order auto-updates. Times are shown in India time. Press Save to apply.</div>
      </div>
      <div className="card space-y-2">
        <div className="flex items-center gap-3">
          <div className="font-medium">Stages customers see</div>
          <span className="text-xs text-slate-500">
            {everyKey.filter((k) => !hidden.has(k)).length} of {everyKey.length} shown · switch a stage off below to keep it to yourselves
          </span>
          <button className="btn-ghost text-xs ml-auto" onClick={() => setShown(everyKey, true)}>Show all</button>
          <button className="btn-ghost text-xs" onClick={() => setShown(everyKey, false)}>Hide all</button>
        </div>
        <div className="text-sm text-slate-600">A hidden stage is never named to a customer. They read this instead, without its date, and moving from one hidden stage to another sends no auto-update:</div>
        <div className="grid md:grid-cols-3 gap-2">
          {LANGS.map((l) => (
            <label key={l.key} className="block space-y-1">
              <span className="text-xs text-slate-500">{l.label}</span>
              <input className="input w-full" maxLength={300} value={opts.hidden_text?.[l.key] ?? ""} placeholder={l.key === "en" ? HIDDEN_DEFAULT.en : general("en") === HIDDEN_DEFAULT.en ? HIDDEN_DEFAULT[l.key] : `Empty: "${general("en")}"`}
                onChange={(e) => setOpts({ ...opts, hidden_text: { ...(opts.hidden_text ?? {}), [l.key]: e.target.value } })} />
            </label>
          ))}
        </div>
      </div>
      <div className="flex gap-2 items-center">
        <input className="input w-64" placeholder="Search statuses" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="text-xs text-slate-400 ml-auto">Status not in the table yet?</span>
        <input className="input w-48 font-mono" placeholder="e.g. DISPATCHED" value={extra} onChange={(e) => setExtra(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && addKey()} />
        <button className="btn-ghost" onClick={addKey}>Add</button>
      </div>
      <div className="card p-0 overflow-auto">
        {!data ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No statuses in the order table yet. Refresh the orders first.</Empty> : (
          <table className="w-full">
            <thead><tr>
              <th className="th w-28">Show to customers</th>
              <th className="th">Status from PPC</th>
              {LANGS.map((l) => <th key={l.key} className="th">{l.label}</th>)}
            </tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key} className={hidden.has(r.key) ? "bg-slate-50" : ""}>
                  <td className="td align-top">
                    <label className="inline-flex items-center gap-2 cursor-pointer text-sm">
                      <input type="checkbox" className="w-4 h-4" checked={!hidden.has(r.key)} aria-label={`Show ${r.key} to customers`}
                        onChange={(e) => setShown([r.key], e.target.checked)} />
                      {hidden.has(r.key) ? <span className="text-slate-500">Hidden</span> : <span className="text-emerald-700">Shown</span>}
                    </label>
                  </td>
                  <td className="td align-top">
                    <div className="font-mono text-sm">{r.key}</div>
                    <div className="text-xs text-slate-400">{r.lines ? `${r.lines} order line${r.lines === 1 ? "" : "s"}` : "not in the table now"}</div>
                  </td>
                  {hidden.has(r.key) ? (
                    <td colSpan={LANGS.length} className="td align-top text-sm text-slate-500">
                      Customers read: <b className="text-slate-700">{general("en")}</b>
                      <button className="btn-ghost text-xs ml-2" onClick={() => setShown([r.key], true)}>Show it</button>
                    </td>
                  ) : LANGS.map((l) => (
                    <td key={l.key} className="td align-top">
                      <input className="input w-full" value={names[r.key]?.[l.key] ?? ""}
                        placeholder={l.key === "en" ? r.default : names[r.key]?.en || r.default}
                        onChange={(e) => set(r.key, l.key, e.target.value)} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

const DEFAULT_OPTS: StatusOptions = { time: "datetime", repeats: "newest", date: "text" };
const HIDDEN_DEFAULT = { en: "In production", hi: "उत्पादन में", gu: "ઉત્પાદનમાં" };

const DEFAULT_LINE = "{status} (since {date}, {time})";
const DATE_BLANKS: [string, string][] = [["{d}", "6"], ["{dd}", "06"], ["{mm}", "12"], ["{mon}", "Dec"], ["{month}", "December"],
  ["{yyyy}", "2026"], ["{yy}", "26"]];
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** A date in the chosen style - the same rule as the server (status_names.date_text). */
function dateText(o: StatusOptions, d = 6, m = 12, y = 2026): string {
  const fmt = o.date === "slash" ? "{dd}/{mm}/{yyyy}" : o.date === "dash" ? "{dd}-{mm}-{yyyy}"
    : o.date === "custom" ? (o.date_format || "{d} {mon} {yyyy}") : "{d} {mon} {yyyy}";
  const two = (n: number) => String(n).padStart(2, "0");
  const parts: [string, string][] = [["{dd}", two(d)], ["{d}", String(d)], ["{mm}", two(m)], ["{month}", MONTHS[m - 1]],
    ["{mon}", MONTHS[m - 1].slice(0, 3)], ["{yyyy}", String(y)], ["{yy}", two(y % 100)]];
  return parts.reduce((s, [b, v]) => s.split(b).join(v), fmt);
}
const BLANKS = ["{status}", "{date}", "{time}"];

/** The owner's line with its blanks filled - the same rule as the server (status_names.fill). */
function fill(fmt: string, status: string, date: string, time: string): string {
  const out = fmt.split("{date}").join(date).split("{time}").join(time).split("{status}").join(status);
  return fmt.includes("{status}") ? out : `${status} ${out}`.trim();
}

/** What SO 34544 / FGLA17235, listed twice in PPC, reads like with these choices. */
function example(o: StatusOptions, wait: string, lang: "en" | "hi" | "gu" = "en"): string {
  const when = (date: string, time: string) => {
    if (o.time === "off") return wait;
    if (o.time === "custom") return fill((o.format?.[lang] || o.format?.en || DEFAULT_LINE).trim(), wait, date, time);
    return `${wait} (since ${o.time === "date" ? date : `${date}, ${time}`})`;
  };
  const newest = when(dateText(o), "4:56 PM");
  if (o.repeats === "newest") return newest;
  return `• FGLA17235: ${newest}
• FGLA17235: ${when(dateText(o, 10, 10), "10:15 AM")}`;
}

/** "Write my own": one line per language with the blanks {status}, {date} and {time}. */
function OwnLine({ opts, onChange, wait }: { opts: StatusOptions; onChange: (o: StatusOptions) => void; wait: StatusWording }) {
  const fmt = opts.format ?? {};
  const [focus, setFocus] = useState<"en" | "hi" | "gu">("en");
  const set = (lang: "en" | "hi" | "gu", v: string) => onChange({ ...opts, format: { ...fmt, [lang]: v } });
  const add = (blank: string) => set(focus, `${(fmt[focus] ?? (focus === "en" ? DEFAULT_LINE : "")).trimEnd()} ${blank}`.trim());
  return (
    <div className="rounded-lg border border-slate-200 p-3 space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-semibold">Your line</span>
        <span className="text-xs text-slate-500">Add a blank to the box you are typing in:</span>
        {BLANKS.map((b) => <button key={b} type="button" className="btn-ghost font-mono normal-case text-xs px-2 py-0.5" onClick={() => add(b)}>{b}</button>)}
      </div>
      {LANGS.map((l) => (
        <div key={l.key} className="grid sm:grid-cols-[90px_1fr] gap-2 items-start">
          <span className="text-sm pt-2">{l.label}</span>
          <div>
            <input className="input w-full" value={fmt[l.key] ?? (l.key === "en" ? DEFAULT_LINE : "")} maxLength={200}
              placeholder={l.key === "en" ? DEFAULT_LINE : `Empty: the English line is used`}
              onFocus={() => setFocus(l.key)} onChange={(e) => set(l.key, e.target.value)} />
            <div className="text-xs text-slate-500 mt-0.5">
              {example({ ...opts, repeats: "newest", format: { ...fmt, en: fmt.en ?? DEFAULT_LINE } }, wait[l.key] || wait.en || "Wait", l.key)}
            </div>
          </div>
        </div>
      ))}
      <div className="text-xs text-slate-500">{"{status}"} = the wording below · {"{date}"} = {dateText(opts)} · {"{time}"} = 4:56 PM (India time). When PPC gives no date, only the status is sent.</div>
    </div>
  );
}

function Choices({ label, value, items, onChange }: { label: string; value: string; items: [string, string, string][]; onChange: (v: string) => void }) {
  return (
    <fieldset className="space-y-1.5">
      <legend className="text-sm font-semibold mb-1">{label}</legend>
      {items.map(([v, title, note]) => (
        <label key={v} className={`flex gap-2 items-start rounded-lg border px-3 py-2 cursor-pointer ${value === v ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
          <input type="radio" className="mt-1" checked={value === v} onChange={() => onChange(v)} />
          <span><span className="font-semibold text-sm">{title}</span><span className="block text-xs text-slate-500">{note}</span></span>
        </label>
      ))}
    </fieldset>
  );
}
