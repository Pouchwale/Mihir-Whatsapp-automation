import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Download, RefreshCw, Save, Wallet } from "lucide-react";
import { Bar, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, watiCredits, type CreditRates, type CreditReport } from "../api";
import { Empty, ErrorBox, Stat, ago, fmt, usePoll, Ago } from "../ui";

const RANGES: [string, number][] = [["Today", 1], ["7 days", 7], ["30 days", 30], ["90 days", 90]];
const TYPES: [keyof CreditRates, string][] = [["UTILITY", "Utility (order updates)"], ["MARKETING", "Marketing"], ["AUTHENTICATION", "Sign-in codes"]];

export function money(n: number | null | undefined, currency = ""): string {
  if (n === null || n === undefined) return "—";
  const sym = !currency || currency.toUpperCase() === "INR" ? "₹" : `${currency} `;
  return `${sym}${n.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

/** The WATI balance, and proof of what this site spent it on. */
export default function WatiCredits() {
  const [range, setRange] = useState<{ days: number; from: string; to: string }>({ days: 30, from: "", to: "" });
  const { data, error, reload } = usePoll(() => watiCredits.get(range), 60000, [JSON.stringify(range)]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [tab, setTab] = useState<"numbers" | "messages">("numbers");

  const refresh = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await watiCredits.refresh();
      setMsg(r.ok ? "Balance read from WATI just now." : r.error || "WATI could not be asked.");
      await reload();
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };

  if (error) return <ErrorBox msg={error} />;
  if (!data) return <div className="text-slate-500">Loading…</div>;
  const cur = data.now?.currency ?? "";
  const low = data.config.low_alert;
  const rated = Object.keys(data.config.rates).length > 0;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="page-title">WATI credits</h1>
        <div className="flex flex-wrap items-center gap-1 ml-2">
          {RANGES.map(([label, days]) => (
            <button key={days} onClick={() => setRange({ days, from: "", to: "" })}
              className={`btn text-xs ${range.days === days && !range.from ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>{label}</button>
          ))}
          <input type="date" className="input text-xs !h-8" aria-label="From date" value={range.from}
            onChange={(e) => setRange({ ...range, from: e.target.value })} />
          <span className="text-xs text-slate-400">to</span>
          <input type="date" className="input text-xs !h-8" aria-label="To date" value={range.to}
            onChange={(e) => setRange({ ...range, to: e.target.value })} />
        </div>
        <div className="ml-auto flex gap-2">
          <button className="btn-ghost" disabled={busy} onClick={refresh}><RefreshCw className="w-4 h-4" /> {busy ? "Reading…" : "Read balance now"}</button>
          <button className="btn-ghost" onClick={() => watiCredits.csv(range).catch((e) => setMsg((e as Error).message))}><Download className="w-4 h-4" /> Download CSV</button>
        </div>
      </div>
      <p className="text-sm text-slate-500 max-w-3xl">
        WATI reports the balance only. The messages below are the WhatsApp templates this site sent (order auto-updates, bulk sends,
        workflows, sign-in codes): those are what WATI charges for. Bot replies within 24 hours of a customer writing are free.
        Costs are <b>estimated</b> from your rates.
      </p>
      {msg && <div className="rounded-lg bg-slate-100 text-sm px-3 py-2">{msg}</div>}
      {data.last_check.ok === false && <ErrorBox msg={`Could not read the balance: ${data.last_check.error}`} />}
      <KeyCard open={data.last_check.ok === false || !data.now} onSaved={refresh} />

      {/* ---- balance today ---- */}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(170px,1fr))] gap-3">
        <Stat label="Balance now" value={data.now ? money(data.now.credit, cur) : "—"}
          tone={data.now && low !== null && data.now.credit < low ? "red" : undefined}
          sub={data.now ? <>read <Ago at={data.now.at} /></> : "not read yet"} />
        <Stat label="Free conversations left" value={data.now?.free_left ?? "—"}
          sub={data.now && data.now.welcome_credit ? `welcome credit ${money(data.now.welcome_credit, cur)}` : undefined} />
        <Stat label="Auto top-up" value={data.now?.auto_charge === true ? "On" : data.now?.auto_charge === false ? "Off" : "—"}
          tone={data.now?.auto_charge === false ? "amber" : undefined} sub="set in WATI" />
        <Stat label="Balance went down by" value={money(data.check.spent, cur)} sub={`${data.from} to ${data.to}`} />
        <Stat label="Paid messages sent" value={data.paid} sub={`${data.free_replies} free bot replies`} />
      </div>

      {/* ---- check against WATI ---- */}
      <div className="card space-y-2">
        <div className="font-medium">Check against WATI</div>
        {!rated ? (
          <div className="text-sm text-amber-700">Enter your rates below to compare what this site sent with what the balance lost.</div>
        ) : (
          <div className="grid sm:grid-cols-3 gap-3 text-sm">
            <Line3 label="Balance went down by (from WATI)" value={money(data.check.spent, cur)} />
            <Line3 label="Explained by this site's messages (estimated)" value={money(data.check.estimated, cur)} />
            <Line3 label="Spent outside this site" value={money(data.check.outside, cur)}
              note={data.check.outside !== null && data.check.outside > 0.5 ? "Messages sent from inside WATI (its broadcasts, agents), or rates set too low." : data.check.outside !== null && data.check.outside < -0.5 ? "Less than estimated: rates may be set too high, or free conversations were used." : "Matches."} />
          </div>
        )}
        {data.check.topped_up > 0 && <div className="text-xs text-slate-500">Topped up in this period: {money(data.check.topped_up, cur)}</div>}
        {data.history_since && <div className="text-xs text-slate-500">Balance history starts {fmt(data.history_since)}. Spending before that cannot be shown.</div>}
      </div>

      {/* ---- day by day ---- */}
      <div className="card">
        <div className="font-medium mb-2">Spent per day</div>
        {data.daily.length === 0 ? <Empty>No balance readings in this period yet. The balance is read every 15 minutes.</Empty> : (
          <div className="h-64">
            <ResponsiveContainer>
              <ComposedChart data={data.daily}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e5e7eb" />
                <XAxis dataKey="day" tick={{ fontSize: 11 }} />
                <YAxis yAxisId="l" tick={{ fontSize: 11 }} label={{ value: "Spent", angle: -90, position: "insideLeft", fontSize: 11 }} />
                <YAxis yAxisId="r" orientation="right" tick={{ fontSize: 11 }} />
                <Tooltip formatter={(v: number) => money(v, cur)} />
                <Legend />
                <Bar yAxisId="l" dataKey="spent" name="Spent" fill="#FE4587" />
                <Line yAxisId="r" dataKey="balance" name="Balance (end of day)" stroke="#149EDA" dot={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        )}
        {data.daily.some((d) => d.topped_up > 0) && (
          <div className="text-xs text-slate-600 mt-2">Top-ups: {data.daily.filter((d) => d.topped_up > 0)
            .map((d) => `${d.day} ${money(d.topped_up, cur)}`).join(" · ")}</div>
        )}
      </div>

      {/* ---- proof ---- */}
      <div className="card p-0">
        <div className="flex flex-wrap items-center gap-2 px-4 pt-3">
          {([["numbers", "Per contact number"], ["messages", "Each paid message"]] as const).map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)} className={`btn text-xs ${tab === k ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>{label}</button>
          ))}
          <span className="text-xs text-slate-500 ml-auto">
            {Object.entries(data.by_source).map(([s, n]) => `${s}: ${n}`).join(" · ")}
          </span>
        </div>
        {tab === "numbers" ? <Numbers data={data} cur={cur} /> : <Messages data={data} cur={cur} />}
      </div>

      <RatesCard data={data} onSaved={reload} />
    </div>
  );
}

function Line3({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-lg bg-slate-50 border border-slate-200 px-3 py-2">
      <div className="text-xs text-slate-500">{label}</div>
      <div className="text-xl font-bold">{value}</div>
      {note && <div className="text-xs text-slate-500 mt-1">{note}</div>}
    </div>
  );
}

function Numbers({ data, cur }: { data: CreditReport; cur: string }) {
  const [q, setQ] = useState("");
  const [sort, setSort] = useState<"paid" | "last">("paid");
  const rows = useMemo(() => {
    const f = q.trim().toLowerCase();
    const got = data.per_number.filter((r) => !f || r.phone.includes(f) || r.name.toLowerCase().includes(f));
    return sort === "last" ? [...got].sort((a, b) => b.last.localeCompare(a.last)) : got;
  }, [data, q, sort]);
  return (
    <div className="p-4 space-y-2">
      <div className="flex gap-2">
        <input className="input w-full sm:w-64" placeholder="Search number or customer" aria-label="Search number or customer" value={q} onChange={(e) => setQ(e.target.value)} />
        <select className="input w-44" aria-label="Sort" value={sort} onChange={(e) => setSort(e.target.value as "paid" | "last")}>
          <option value="paid">Most paid messages</option>
          <option value="last">Latest sent</option>
        </select>
      </div>
      {rows.length === 0 ? <Empty>No paid messages in this period.</Empty> : (
        <div className="overflow-auto max-h-[480px]">
          <table className="w-full">
            <thead><tr><th className="th">Number</th><th className="th">Customer</th><th className="th">Paid messages</th>
              <th className="th">Estimated cost</th><th className="th">Free bot replies</th><th className="th">Last paid message</th></tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.phone}>
                  <td className="td font-mono text-sm">{r.phone}</td>
                  <td className="td text-sm">{r.name || <span className="text-slate-400">not on the customer list</span>}</td>
                  <td className="td">{r.paid}</td>
                  <td className="td">{money(r.cost, cur)}</td>
                  <td className="td text-slate-500">{r.free_replies}</td>
                  <td className="td text-sm text-slate-500">{fmt(r.last)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function Messages({ data, cur }: { data: CreditReport; cur: string }) {
  const [q, setQ] = useState("");
  const [shown, setShown] = useState(100);
  const rows = useMemo(() => {
    const f = q.trim().toLowerCase();
    return data.items.filter((i) => !f || i.phone.includes(f) || i.name.toLowerCase().includes(f) || i.template.toLowerCase().includes(f) || i.source.toLowerCase().includes(f));
  }, [data, q]);
  return (
    <div className="p-4 space-y-2">
      <input className="input w-full sm:w-64" placeholder="Search number, customer, template" aria-label="Search messages" value={q} onChange={(e) => { setQ(e.target.value); setShown(100); }} />
      {rows.length === 0 ? <Empty>No paid messages in this period.</Empty> : (
        <div className="overflow-auto max-h-[480px]">
          <table className="w-full">
            <thead><tr><th className="th">Sent</th><th className="th">Number</th><th className="th">Customer</th><th className="th">Template</th>
              <th className="th">Type</th><th className="th">From</th><th className="th">Estimated cost</th></tr></thead>
            <tbody>
              {rows.slice(0, shown).map((i, n) => (
                <tr key={n}>
                  <td className="td text-sm text-slate-500 whitespace-nowrap">{fmt(i.at)}</td>
                  <td className="td font-mono text-sm">{i.phone}</td>
                  <td className="td text-sm">{i.name}</td>
                  <td className="td text-sm font-mono">{i.template}</td>
                  <td className="td text-sm">{i.category ? i.category.toLowerCase() : <span className="text-slate-400">unknown</span>}</td>
                  <td className="td text-sm">{i.source}</td>
                  <td className="td">{money(i.cost, cur)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > shown && <button className="btn-ghost text-xs m-2" onClick={() => setShown(shown + 200)}>Show more ({rows.length - shown} left)</button>}
        </div>
      )}
    </div>
  );
}

function RatesCard({ data, onSaved }: { data: CreditReport; onSaved: () => void }) {
  const [rates, setRates] = useState<Record<string, string>>({});
  const [low, setLow] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const saved = JSON.stringify(data.config);
  useEffect(() => {
    setRates(Object.fromEntries(TYPES.map(([k]) => [k, data.config.rates[k] === undefined ? "" : String(data.config.rates[k])])));
    setLow(data.config.low_alert === null ? "" : String(data.config.low_alert));
  }, [saved]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      const r: CreditRates = {};
      TYPES.forEach(([k]) => { if (rates[k]?.trim()) r[k] = Number(rates[k]); });
      await watiCredits.save({ rates: r, low_alert: low.trim() ? Number(low) : null });
      setMsg("Saved.");
      onSaved();
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="card space-y-3">
      <div className="flex items-center gap-2 font-medium"><Wallet className="w-4 h-4" /> Rates and warning</div>
      <div className="text-sm text-slate-600">What WATI charges per template message, from your WATI bill or price list. A template whose type is not known is priced as utility.</div>
      <div className="grid sm:grid-cols-4 gap-3">
        {TYPES.map(([k, label]) => (
          <label key={k} className="block space-y-1">
            <span className="text-xs font-medium text-slate-600">{label}</span>
            <input className="input w-full" inputMode="decimal" placeholder="e.g. 0.12" value={rates[k] ?? ""}
              onChange={(e) => setRates({ ...rates, [k]: e.target.value })} />
          </label>
        ))}
        <label className="block space-y-1">
          <span className="text-xs font-medium text-slate-600">Warn me when the balance is below</span>
          <input className="input w-full" inputMode="decimal" placeholder="e.g. 500 (empty = no warning)" value={low} onChange={(e) => setLow(e.target.value)} />
        </label>
      </div>
      <div className="flex items-center gap-3">
        <button className="btn-primary" disabled={busy} onClick={save}><Save className="w-4 h-4" /> Save</button>
        {msg && <span className="text-sm text-slate-600">{msg}</span>}
        <span className="text-xs text-slate-500 ml-auto">The warning goes to whoever gets "WhatsApp (WATI) connection" alerts (<Link className="underline" to="/system">System</Link>).</span>
      </div>
    </div>
  );
}

/** A WATI "scoped" API key just for reading the balance: WATI's newer API refuses the classic key. */
function KeyCard({ open, onSaved }: { open: boolean; onSaved: () => void }) {
  const conn = usePoll(() => api.connections(), 0);
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const isSet = !!conn.data?.fields?.wati_credits_token?.is_set;
  const save = async (value: string) => {
    setBusy(true); setMsg(null);
    try {
      const r = await api.saveConnections({ wati_credits_token: value });
      if (!r.ok) { setMsg(Object.values(r.errors).join(" ") || "Not saved."); return; }
      setKey(""); setMsg(value ? "Saved. Reading the balance with it…" : "Removed.");
      await conn.reload();
      if (value) onSaved();
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <details className="card text-sm" open={open && !isSet}>
      <summary className="cursor-pointer font-medium">WATI key for credits {isSet ? <span className="text-emerald-700 font-normal">· added</span> : <span className="text-slate-500 font-normal">· not added</span>}</summary>
      <div className="space-y-2 pt-2">
        <ol className="list-decimal ml-5 text-slate-600 space-y-0.5">
          <li>In WATI, open <b>Developers → API keys &amp; agents</b> and create a new API key.</li>
          <li>Give it the permission <span className="font-mono">accountv3:read</span> (reading only - nothing else is needed).</li>
          <li>Paste it here and Save. It is kept encrypted and used only to read the balance. Owners only.</li>
        </ol>
        <div className="flex flex-wrap gap-2">
          <input className="input flex-1 min-w-[240px] font-mono" type="password" autoComplete="off" aria-label="WATI key for credits"
            placeholder={isSet ? "A key is saved - paste a new one to replace it" : "Paste the WATI API key"} value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="btn-primary" disabled={busy || !key.trim()} onClick={() => save(key.trim())}><Save className="w-4 h-4" /> Save</button>
          {isSet && <button className="btn-ghost" disabled={busy} onClick={() => save("")}>Remove</button>}
        </div>
        {msg && <div className="text-slate-600">{msg}</div>}
      </div>
    </details>
  );
}

/** The small balance box on the Overview page: the amount only, and a link to the full page. */
export function CreditBox() {
  const { data } = usePoll(() => watiCredits.balance(), 300000);
  if (!data) return null;
  const isLow = data.credit !== null && data.low_alert !== null && data.credit < data.low_alert;
  return (
    <Link to="/wati-credits" className="card block hover:border-brand-500 transition-colors" title="Open WATI credits">
      <div className="text-[11px] font-extrabold uppercase tracking-[0.06em] text-slate-600">WATI credits</div>
      <div className={`font-display font-black text-3xl leading-none mt-2 ${isLow ? "text-rose-600" : "text-ink"}`}>
        {data.credit === null ? "—" : money(data.credit, data.currency)}
      </div>
      <div className="text-xs text-slate-500 mt-1">{data.at ? <>updated <Ago at={data.at} /></> : data.error || "not read yet"}</div>
    </Link>
  );
}
