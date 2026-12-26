import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Download, Trash2 } from "lucide-react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type NewNumberRow, type NewNumberStatus } from "../api";
import { Stat, ago, Empty, ErrorBox, fmt, usePoll, Ago } from "../ui";
import { downloadCsv } from "../workflow/files";

const STATUS: Record<NewNumberStatus, { label: string; badge: string; color: string }> = {
  wrote_only: { label: "Wrote in, no details yet", badge: "bg-amber-100 text-amber-800", color: "#F3E33F" },
  signed_up: { label: "Left their details", badge: "bg-sky-100 text-sky-800", color: "#149EDA" },
  customer_now: { label: "Now a customer", badge: "bg-emerald-100 text-emerald-700", color: "#22A06B" },
};
const RANGES: [string, number][] = [["Today", 1], ["7 days", 7], ["30 days", 30], ["90 days", 90], ["All time", 0]];
const DAY = 24 * 3600 * 1000;

type Filters = { days: number; from: string; to: string; status: "" | NewNumberStatus; workflow: string; q: string; tests: boolean; sort: string };

/** Every number that is not in the customer Excel and wrote in - whether it left its details in a
 *  workflow or only said hello. Kept apart from the customer Excel on purpose: that list decides who
 *  may see orders, and nothing typed into a chat may ever grant that. */
export default function NewCustomers() {
  const { data, error, reload } = usePoll(() => api.newNumbers(), 15000);
  const [f, setF] = useState<Filters>({ days: 30, from: "", to: "", status: "", workflow: "", q: "", tests: true, sort: "recent" });
  const set = (p: Partial<Filters>) => setF((o) => ({ ...o, ...p }));
  const all = data?.rows ?? [];
  const titles = Object.fromEntries((data?.workflows ?? []).map((w) => [w.key, w.title]));

  // date range and test numbers first: the tiles and the chart count within these
  const inRange = useMemo(() => {
    const start = f.from ? new Date(`${f.from}T00:00:00`).getTime()
      : f.days ? (f.days === 1 ? new Date().setHours(0, 0, 0, 0) : Date.now() - f.days * DAY) : 0;
    const end = f.to ? new Date(`${f.to}T23:59:59`).getTime() : Infinity;
    return all.filter((r) => {
      if (!f.tests && r.is_test) return false;
      const t = r.first_at ? new Date(r.first_at).getTime() : 0;
      return t >= start && t <= end;
    });
  }, [all, f.days, f.from, f.to, f.tests]);

  const rows = useMemo(() => {
    const q = f.q.trim().toLowerCase();
    const kept = inRange.filter((r) => {
      if (f.status && r.status !== f.status) return false;
      if (f.workflow && !r.workflows.includes(f.workflow)) return false;
      if (q) {
        const hay = [r.phone, r.name, r.whatsapp_name, r.last_text, ...Object.values(r.details)].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    const by: Record<string, (r: NewNumberRow) => string | number> = {
      recent: (r) => r.last_at ?? "", newest: (r) => r.first_at ?? "", messages: (r) => r.messages_in,
    };
    if (f.sort === "oldest") return kept.sort((a, b) => (a.first_at ?? "").localeCompare(b.first_at ?? ""));
    const key = by[f.sort] ?? by.recent;
    return kept.sort((a, b) => (key(a) < key(b) ? 1 : key(a) > key(b) ? -1 : 0));
  }, [inRange, f.status, f.workflow, f.q, f.sort]);

  const count = (s: NewNumberStatus) => inRange.filter((r) => r.status === s).length;
  const perDay = useMemo(() => {
    const days = new Map<string, Record<NewNumberStatus, number>>();
    for (const r of inRange) {
      if (!r.first_at) continue;
      const d = new Date(r.first_at).toLocaleDateString("en-CA"); // yyyy-mm-dd, local day
      const row = days.get(d) ?? { wrote_only: 0, signed_up: 0, customer_now: 0 };
      row[r.status] += 1;
      days.set(d, row);
    }
    return [...days.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([date, v]) => ({ date: date.slice(5), ...v }));
  }, [inRange]);
  const fields = Array.from(new Set(rows.flatMap((r) => Object.keys(r.details))));

  const exportCsv = () => downloadCsv(`new-customers-${new Date().toISOString().slice(0, 10)}.csv`, [
    ["Phone", "Name", "WhatsApp name", "Status", ...fields, "Last message", "Messages", "Workflows", "First wrote", "Last wrote", "Test number"],
    ...rows.map((r) => [r.phone, r.name, r.whatsapp_name, STATUS[r.status].label, ...fields.map((k) => r.details[k] ?? ""),
      r.last_text, String(r.messages_in), r.workflows.map((k) => titles[k] ?? k).join("; "), r.first_at ?? "", r.last_at ?? "",
      r.is_test ? "yes" : "no"]),
  ]);

  const remove = async (phone: string) => {
    if (!confirm(`Clear what ${phone} told the sign-up workflow? If they write again, the new-numbers workflow asks them again.`)) return;
    await api.deleteNewCustomer(phone);
    await reload();
  };

  const tile = (label: string, value: number, sub: string, status: "" | NewNumberStatus, tone?: string) => (
    <button type="button" onClick={() => set({ status: f.status === status ? "" : status })} aria-pressed={f.status === status}
      title="Show only these in the list below"
      className={`text-left rounded-xl transition ${f.status === status ? "ring-2 ring-brand-500" : "hover:ring-2 hover:ring-slate-200"}`}>
      <Stat label={label} value={value} sub={sub} tone={tone} />
    </button>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start gap-3">
        <div>
          <h1 className="page-title">New customers</h1>
          <p className="text-sm text-slate-500 max-w-3xl">
            Every number that is not in your customer Excel and wrote in - whether it left its details in a workflow or only
            said hello. They cannot see any orders. Add them to SAP and the next customer sync makes them customers like any other.
          </p>
        </div>
        <button className="btn-ghost ml-auto" disabled={!rows.length} onClick={exportCsv}>
          <Download className="w-4 h-4" /> Download CSV
        </button>
      </div>
      <ErrorBox msg={error} />

      {/* ---- when they first wrote ---- */}
      <div className="flex flex-wrap items-center gap-1">
        <span className="text-xs font-semibold text-slate-600 mr-1">First wrote in:</span>
        {RANGES.map(([label, days]) => (
          <button key={label} onClick={() => set({ days, from: "", to: "" })}
            className={`btn text-xs ${f.days === days && !f.from && !f.to ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>
            {label}
          </button>
        ))}
        <input type="date" className="input text-xs !h-8" value={f.from} aria-label="From date" onChange={(e) => set({ from: e.target.value })} />
        <span className="text-xs text-slate-400">to</span>
        <input type="date" className="input text-xs !h-8" value={f.to} aria-label="To date" onChange={(e) => set({ to: e.target.value })} />
        <label className="ml-3 flex items-center gap-1.5 text-xs font-semibold text-slate-600">
          <input type="checkbox" checked={f.tests} onChange={(e) => set({ tests: e.target.checked })} /> Include test numbers
        </label>
      </div>

      {/* ---- the numbers, each also a filter ---- */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {tile("New numbers", inRange.length, `${inRange.reduce((n, r) => n + r.messages_in, 0)} messages from them`, "")}
        {tile("Wrote in, no details", count("wrote_only"), "follow up or wait for them", "wrote_only", count("wrote_only") ? "amber" : undefined)}
        {tile("Left their details", count("signed_up"), "ready to add to SAP", "signed_up")}
        {tile("Now customers", count("customer_now"), "added to SAP since", "customer_now", "green")}
      </div>

      <div className="card">
        <div className="font-medium mb-2">New numbers by the day they first wrote</div>
        <div className="h-56">
          {perDay.length === 0 ? (
            <div className="text-sm text-slate-500 pt-20 text-center">No new numbers in this range.</div>
          ) : (
            <ResponsiveContainer>
              <BarChart data={perDay}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E2DE" />
                <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                {(Object.keys(STATUS) as NewNumberStatus[]).map((s) => (
                  <Bar key={s} dataKey={s} name={STATUS[s].label} stackId="n" fill={STATUS[s].color} />
                ))}
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      {/* ---- the list ---- */}
      <div className="flex flex-wrap items-center gap-2">
        <input className="input text-sm !h-8 w-64" placeholder="Search number, name, details, message…" aria-label="Search new customers"
          value={f.q} onChange={(e) => set({ q: e.target.value })} />
        <select className="input text-xs !h-8" value={f.status} aria-label="Status" onChange={(e) => set({ status: e.target.value as Filters["status"] })}>
          <option value="">Any status</option>
          {(Object.keys(STATUS) as NewNumberStatus[]).map((s) => <option key={s} value={s}>{STATUS[s].label}</option>)}
        </select>
        <select className="input text-xs !h-8" value={f.workflow} aria-label="Workflow" onChange={(e) => set({ workflow: e.target.value })}>
          <option value="">Any workflow</option>
          {(data?.workflows ?? []).map((w) => <option key={w.key} value={w.key}>{w.title}</option>)}
        </select>
        <select className="input text-xs !h-8" value={f.sort} aria-label="Sort" onChange={(e) => set({ sort: e.target.value })}>
          <option value="recent">Latest message first</option>
          <option value="newest">Newest number first</option>
          <option value="oldest">Oldest number first</option>
          <option value="messages">Most messages first</option>
        </select>
        <span className="text-xs text-slate-500 ml-auto">{rows.length} of {inRange.length} shown</span>
      </div>

      <div className="card p-0 overflow-auto">
        {rows.length === 0 ? (
          <Empty>
            {all.length === 0
              ? "No new numbers yet. Everyone who writes in and is not in your customer Excel appears here."
              : "No new numbers match these filters."}
          </Empty>
        ) : (
          <table className="w-full">
            <thead>
              <tr>
                <th className="th">Phone</th>
                <th className="th">Name</th>
                <th className="th">Status</th>
                <th className="th">What they told us</th>
                <th className="th">Last message</th>
                <th className="th">Workflows</th>
                <th className="th">First wrote</th>
                <th className="th">Last wrote</th>
                <th className="th"></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.phone}>
                  <td className="td font-mono whitespace-nowrap">
                    <Link className="text-brand-700 hover:underline" to={`/messages?phone=${r.phone}`}>{r.phone}</Link>
                    {r.is_test && <span className="badge bg-slate-100 text-ink ml-1">test</span>}
                  </td>
                  <td className="td">
                    <div className="font-medium">{r.name || "—"}</div>
                    {r.whatsapp_name && r.whatsapp_name !== r.name && <div className="text-xs text-slate-500">WhatsApp: {r.whatsapp_name}</div>}
                  </td>
                  <td className="td"><span className={`badge whitespace-nowrap ${STATUS[r.status].badge}`}>{STATUS[r.status].label}</span></td>
                  <td className="td text-xs">
                    {Object.keys(r.details).length === 0 ? <span className="text-slate-400">—</span>
                      : Object.entries(r.details).map(([k, v]) => <div key={k}><span className="font-mono text-slate-400">{k}</span> {v}</div>)}
                  </td>
                  <td className="td text-xs max-w-xs">
                    <div className="truncate" title={r.last_text}>{r.last_text || "—"}</div>
                    <div className="text-slate-400">{r.messages_in} message{r.messages_in === 1 ? "" : "s"}</div>
                  </td>
                  <td className="td text-xs">
                    {r.workflows.length === 0 ? "—" : r.workflows.map((k) => (
                      <div key={k}><Link className="text-brand-700 hover:underline" to={`/workflows/${k}`}>{titles[k] ?? k}</Link></div>
                    ))}
                  </td>
                  <td className="td text-xs text-slate-500 whitespace-nowrap" title={fmt(r.first_at)}><Ago at={r.first_at} /></td>
                  <td className="td text-xs text-slate-500 whitespace-nowrap" title={fmt(r.last_at)}><Ago at={r.last_at} /></td>
                  <td className="td text-right">
                    {r.status !== "wrote_only" && (
                      <button className="btn-ghost !h-8 !w-8 !px-0 text-rose-600" aria-label={`Clear details of ${r.phone}`}
                        title="Clear what they told us" onClick={() => remove(r.phone)}><Trash2 className="w-4 h-4" /></button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
