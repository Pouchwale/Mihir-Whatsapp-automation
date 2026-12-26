import { useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type ConversationRow, type HandoverInfo, type Overview as OverviewData } from "../api";
import { AssignBox, ChatPanel } from "../conversation";
import { Badge, Empty, ErrorBox, Stat, ago, dur, fmt, usePoll, Ago, Elapsed, Until } from "../ui";

const RANGES: [string, number][] = [["Today", 1], ["7 days", 7], ["30 days", 30], ["90 days", 90]];
const PAGE = 20;

/** Workflows first: who went through a workflow, which workflows they used, and their recent chats.
 *  Below them, one card says whether the order data is being fetched properly, pouch reports apart. */
export default function Overview() {
  const [days, setDays] = useState(7);
  const [shown, setShown] = useState(PAGE);
  const [sel, setSel] = useState<string | null>(null);
  const [assign, setAssign] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  // answered=workflow keeps only numbers a workflow replied to; 500 is the server's page limit
  const ins = usePoll(() => api.insights({ days, answered: "workflow", sort: "recent", limit: 500, offset: 0 }), 10000, [days]);
  const wfs = usePoll(() => api.workflows(), 15000);
  const people = usePoll(() => api.handovers(), 5000);
  const runs = usePoll(() => api.workflowRuns(), 5000);
  const stats = usePoll(() => api.workflowStats(days), 10000, [days]);
  const team = usePoll(() => api.team(), 60000);
  const ov = usePoll(() => api.overview(), 10000);

  if (ins.error || wfs.error) return <ErrorBox msg={ins.error || wfs.error} />;
  if (!ins.data || !wfs.data) return <div className="text-slate-500">Loading…</div>;

  const rows: ConversationRow[] = ins.data.rows;
  const heldBy = (phone: string): HandoverInfo | null => (people.data ?? []).find((p) => p.phone === phone) ?? null;
  const refresh = async () => { await ins.reload(); await people.reload(); };
  const toPerson = (r: ConversationRow) => r.agent > 0 || r.with_person_now;
  const replies = ins.data.per_day.reduce((n, d) => n + d.workflow, 0);
  const live = wfs.data.filter((w) => w.enabled).length;
  const usage = new Map(ins.data.workflows.map((w) => [w.key, w]));

  const table = wfs.data.map((w) => {
    const mine = rows.filter((r) => r.workflows.includes(w.key));
    const last = mine.reduce<string | null>((m, r) => (r.last_at && (!m || r.last_at > m) ? r.last_at : m), null);
    return {
      ...w,
      people: usage.get(w.key)?.people ?? 0,
      messages: usage.get(w.key)?.messages ?? 0,
      handed: mine.filter(toPerson).length,
      last,
      now: (runs.data ?? []).filter((r) => r.workflow === w.key).length,
      timing: stats.data?.workflows[w.key],
    };
  }).sort((a, b) => b.people - a.people || Number(b.enabled) - Number(a.enabled) || a.title.localeCompare(b.title));

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="page-title">Overview</h1>
        <div className="flex flex-wrap items-center gap-1 ml-2">
          {RANGES.map(([label, d]) => (
            <button key={d} onClick={() => { setDays(d); setShown(PAGE); }}
              className={`btn text-xs ${days === d ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>
              {label}
            </button>
          ))}
        </div>
      </div>

      {msg && <div className="rounded-lg bg-slate-100 text-sm px-3 py-2">{msg}</div>}

      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <Stat label="In a workflow right now" value={(runs.data ?? []).length}
          sub={`${(runs.data ?? []).filter((r) => r.status === "waiting").length} waiting on a timer`} tone={(runs.data ?? []).length ? "green" : undefined} />
        <Stat label="People in a workflow" value={ins.data.totals.with_workflow} sub="different numbers" />
        <Stat label="Workflow replies" value={replies} sub="messages sent by workflows" />
        <Stat label="Went to a person" value={rows.filter(toPerson).length}
          sub={`${rows.filter((r) => r.with_person_now).length} with a person now`} />
        <Stat label="Workflows live" value={`${live} / ${wfs.data.length}`}
          sub={wfs.data.length - live ? `${wfs.data.length - live} switched off or draft` : wfs.data.length ? "all switched on" : "none yet"} />
      </div>

      <div className="card">
        <div className="font-medium mb-2">Workflow replies, day by day</div>
        <div className="h-56">
          {ins.data.per_day.every((d) => !d.workflow) ? (
            <div className="text-sm text-slate-500 pt-20 text-center">No workflow replied to anyone in this range.</div>
          ) : (
            <ResponsiveContainer>
              <BarChart data={ins.data.per_day}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E2DE" />
                <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Bar dataKey="workflow" name="Workflow replies" fill="#FE4587" />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      <div className="card p-0">
        <div className="flex items-center gap-2 px-4 pt-3 pb-2">
          <div className="font-medium text-sm">In a workflow right now</div>
          <div className="text-xs text-slate-500">updates every 5 seconds; times count up live</div>
        </div>
        {(runs.data ?? []).length === 0 ? (
          <Empty>Nobody is inside a workflow at the moment.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className="th">Number</th><th className="th">Customer</th><th className="th">Workflow</th><th className="th">Step now</th>
                  <th className="th">State</th><th className="th">Started</th><th className="th">Time inside</th><th className="th">Last activity</th><th className="th"></th>
                </tr>
              </thead>
              <tbody>
                {(runs.data ?? []).map((r) => (
                  <tr key={r.phone} className="cursor-pointer hover:bg-slate-50" onClick={() => setSel(r.phone)} title={`Open the chat with ${r.phone}`}>
                    <td className="td font-mono text-xs">{r.phone}</td>
                    <td className="td text-sm">{rows.find((x) => x.phone === r.phone)?.name || <span className="text-slate-400">—</span>}</td>
                    <td className="td text-sm">{r.title}</td>
                    <td className="td text-xs">{r.step || <span className="text-slate-400">—</span>}</td>
                    <td className="td text-xs">
                      {r.status === "waiting" ? <Badge tone="amber">waiting · next <Until at={r.due_at} /></Badge>
                        : r.status === "running" ? <Badge tone="blue">sending</Badge> : <Badge tone="green">waiting for the customer</Badge>}
                    </td>
                    <td className="td text-xs text-slate-500"><Ago at={r.started_at} /></td>
                    <td className="td text-sm font-bold tabular-nums"><Elapsed from={r.started_at} /></td>
                    <td className="td text-xs text-slate-500"><Ago at={r.updated_at} /></td>
                    <td className="td text-right text-xs text-brand-700">Open chat</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card p-0">
        <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
          <div className="font-medium text-sm">Workflows</div>
          <div className="text-xs text-slate-500">{stats.data?.since_log_began
            ? <>run times counted from {fmt(stats.data.since_log_began)}</> : "run times start being counted with the next run that ends"}</div>
        </div>
        {table.length === 0 ? (
          <Empty>No workflows yet. <Link to="/workflows" className="text-brand-700 underline">Create one</Link>.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className="th">Name</th><th className="th">State</th><th className="th">People</th>
                  <th className="th">In it now</th><th className="th">Messages</th><th className="th">Went to a person</th>
                  <th className="th" title="Runs that ended in this range">Runs ended</th><th className="th">Average time</th><th className="th">Longest</th>
                  <th className="th">Last used</th><th className="th"></th>
                </tr>
              </thead>
              <tbody>
                {table.map((w) => (
                  <tr key={w.key} className="hover:bg-slate-50">
                    <td className="td text-sm font-medium">{w.title}</td>
                    <td className="td text-xs">
                      {w.enabled ? <Badge tone="green">live</Badge> : w.published_version ? <Badge tone="amber">published, off</Badge> : <Badge>draft</Badge>}
                    </td>
                    <td className="td text-sm">{w.people}</td>
                    <td className="td text-sm">{w.now ? <Badge tone="green">{w.now}</Badge> : <span className="text-slate-400">—</span>}</td>
                    <td className="td text-sm">{w.messages}</td>
                    <td className="td text-sm">{w.handed || <span className="text-slate-400">—</span>}</td>
                    <td className="td text-sm" title={w.timing ? Object.entries(w.timing.outcomes).map(([k, n]) => `${k}: ${n}`).join("\n") : undefined}>{w.timing?.runs ?? <span className="text-slate-400">—</span>}</td>
                    <td className="td text-sm">{w.timing?.avg_seconds != null ? dur(w.timing.avg_seconds) : <span className="text-slate-400">—</span>}</td>
                    <td className="td text-sm">{w.timing?.max_seconds != null ? dur(w.timing.max_seconds) : <span className="text-slate-400">—</span>}</td>
                    <td className="td text-xs text-slate-500" title={fmt(w.last)}>{<Ago at={w.last} empty={"not in this range"} />}</td>
                    <td className="td text-right text-xs"><Link to={`/workflows/${w.key}`} className="text-brand-700">Open</Link></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="card p-0">
        <div className="flex items-center gap-2 px-4 pt-3 pb-2">
          <div className="font-medium text-sm">Recent workflow conversations</div>
          <div className="text-xs text-slate-500">{rows.length} number{rows.length === 1 ? "" : "s"}</div>
        </div>
        {rows.length === 0 ? (
          <Empty>Nobody went through a workflow in this range.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className="th">Number</th><th className="th">Customer</th><th className="th">Workflow</th>
                  <th className="th">Workflow replies</th><th className="th">Person</th><th className="th">Last message</th><th className="th"></th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, shown).map((r) => (
                  <tr key={r.phone} className="cursor-pointer hover:bg-slate-50" onClick={() => setSel(r.phone)}
                    title={`Open the chat with ${r.phone}`}>
                    <td className="td font-mono text-xs">{r.phone}</td>
                    <td className="td text-sm">{r.name || <span className="text-slate-400">not in your list</span>}</td>
                    <td className="td text-xs">{r.workflow_titles.join(", ")}</td>
                    <td className="td text-sm">{r.workflow}</td>
                    <td className="td text-xs">
                      {r.with_person_now ? <Badge tone="violet">{r.assignee || "with a person"}</Badge>
                        : r.agent ? <span className="text-slate-500">was handed over</span> : <span className="text-slate-400">—</span>}
                    </td>
                    <td className="td text-xs text-slate-500" title={fmt(r.last_at)}><Ago at={r.last_at} /></td>
                    <td className="td text-right text-xs text-brand-700">Open chat</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {rows.length > shown && (
              <div className="px-4 py-2 border-t border-slate-100">
                <button className="btn-ghost text-xs" onClick={() => setShown((n) => n + PAGE)}>
                  Show {Math.min(PAGE, rows.length - shown)} more
                </button>
              </div>
            )}
          </div>
        )}
      </div>

      {ov.data ? <OrderData data={ov.data} /> : ov.error ? <ErrorBox msg={`Order data: ${ov.error}`} /> : null}

      {sel && (
        <ChatPanel phone={sel} held={heldBy(sel)} onClose={() => setSel(null)}
          onAssign={() => setAssign(sel)} onChanged={refresh} />
      )}
      {assign && (
        <AssignBox phone={assign} current={heldBy(assign)} team={team.data ?? []} onClose={() => setAssign(null)}
          onDone={async (warning) => { if (warning) setMsg(warning); await refresh(); await team.reload(); }} />
      )}
    </div>
  );
}

/** "bom-pouch-archived" -> "Pouch - archived". */
function sourceLabel(name: string): string {
  if (!name) return "Source not recorded";
  const words = name.split(/[-_]+/).filter((w) => w && w.toLowerCase() !== "bom");
  const last = (words[words.length - 1] || "").toLowerCase();
  const state = ["open", "archived", "closed", "active"].includes(last) ? words.pop() : "";
  const what = words.map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w)).join(" / ");
  return (what || name) + (state ? ` - ${state}` : "");
}

/** Is the order data arriving? The last refresh, each report it read (pouch reports first, with
 *  their own subtotal), and the customer list the bot checks numbers against. */
function OrderData({ data }: { data: OverviewData }) {
  const run = data.last_runs.orders;
  const cust = data.last_runs.customers;
  const h = data.health;
  const every = Number(data.config.order_refresh_minutes) || 0;
  const cached = new Map((data.orders_by_source ?? []).filter((s) => !s.test).map((s) => [s.name, s]));
  const isPouch = (n: string) => /pouch/i.test(n);
  const srcs = [...(run?.sources ?? [])].sort((a, b) => Number(isPouch(b.name)) - Number(isPouch(a.name)));
  const pouch = srcs.filter((s) => isPouch(s.name));
  const total = (list: typeof srcs, k: "fetched" | "left_out" | "skipped" | "not_shared" | "kept") => list.reduce((n, s) => n + (s[k] ?? 0), 0);
  const inCache = (list: typeof srcs) => list.reduce((n, s) => n + (cached.get(s.name)?.rows ?? 0), 0);
  const filterNote = (run?.warnings ?? []).find((w) => /rows kept/.test(w));
  const skip = String(data.config.orders_skip_products ?? "").split(",").filter(Boolean);
  const cell = "td text-right tabular-nums";
  // a refresh older than three intervals means the job has stopped, whatever the last one said
  const late = !!run && every > 0 && Date.now() - new Date(run.started_at.endsWith("Z") ? run.started_at : run.started_at + "Z").getTime() > every * 3 * 60000;

  return (
    <div className="card p-0">
      <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
        <div className="font-medium text-sm">Order status data</div>
        {!run ? <Badge tone="red">never fetched</Badge>
          : !run.ok ? <Badge tone="red">last fetch failed</Badge>
          : late || h.orders_stale ? <Badge tone="amber">not fetched recently</Badge>
          : <Badge tone="green">fetching OK</Badge>}
        <div className="text-xs text-slate-500">
          {run ? <>last fetch <Ago at={run.started_at} /></> : ""}{every ? ` · every ${every} min` : ""}
          {` · ${data.counts.orders} order lines, ${data.counts.distinct_so} SO numbers cached`}
        </div>
      </div>
      {run && !run.ok && <div className="px-4 pb-2"><ErrorBox msg={`${run.error ?? "failed"} - customers are still answered from the last good fetch.`} /></div>}

      {srcs.length === 0 ? (
        <Empty>{run ? "This fetch did not record each report separately." : "No order fetch has run yet."}</Empty>
      ) : (
        <div className="overflow-auto">
          <table className="w-full">
            <thead>
              <tr>
                <th className="th">Report</th><th className="th text-right">Fetched</th><th className="th text-right" title="Left out by the row filter on Data sources">Filtered out</th>
                <th className="th text-right" title="No SO number or no customer">Skipped</th><th className="th text-right" title="A product kind switched off on Data sources">Not shared</th><th className="th text-right">Kept</th><th className="th text-right">In cache now</th>
              </tr>
            </thead>
            <tbody>
              {srcs.map((s) => (
                <tr key={s.name + s.url} className={isPouch(s.name) ? "bg-pink-50/40" : ""}>
                  <td className="td text-sm"><span className="font-medium">{sourceLabel(s.name)}</span>
                    {(s.not_shared ?? 0) > 0 && s.kept === 0 && <span className="ml-2"><Badge>not shared</Badge></span>}
                    {s.fetched === 0 && <span className="ml-2"><Badge tone="amber">sent nothing</Badge></span>}</td>
                  <td className={cell}>{s.fetched}</td><td className={cell}>{s.left_out || "-"}</td><td className={cell}>{s.skipped || "-"}</td>
                  <td className={cell}>{s.not_shared || "-"}</td><td className={`${cell} font-bold`}>{s.kept}</td><td className={cell}>{cached.get(s.name)?.rows ?? 0}</td>
                </tr>
              ))}
              {pouch.length > 0 && (
                <tr className="font-bold bg-pink-50">
                  <td className="td text-sm">Pouch only</td><td className={cell}>{total(pouch, "fetched")}</td><td className={cell}>{total(pouch, "left_out")}</td>
                  <td className={cell}>{total(pouch, "skipped")}</td><td className={cell}>{total(pouch, "not_shared")}</td><td className={cell}>{total(pouch, "kept")}</td><td className={cell}>{inCache(pouch)}</td>
                </tr>
              )}
              <tr className="font-bold">
                <td className="td text-sm">All reports</td><td className={cell}>{total(srcs, "fetched")}</td><td className={cell}>{total(srcs, "left_out")}</td>
                <td className={cell}>{total(srcs, "skipped")}</td><td className={cell}>{total(srcs, "not_shared")}</td><td className={cell}>{total(srcs, "kept")}</td><td className={cell}>{inCache(srcs)}</td>
              </tr>
            </tbody>
          </table>
        </div>
      )}

      <div className="px-4 py-3 border-t border-slate-100 text-xs text-slate-600 space-y-1">
        <div>Shared with customers: {[["pouch", "Pouches"], ["label_sleeve", "Labels & sleeves"]].map(([k, label]) => (
          <span key={k} className="mr-1.5">{skip.includes(k) ? <Badge>{label}: not shared</Badge> : <Badge tone="green">{label}: shared</Badge>}</span>
        ))} <Link to="/imports" className="text-brand-700">change</Link></div>
        {filterNote && <div>Row filter: {filterNote}</div>}
        <div>
          Customer list: <b>{data.counts.customers}</b> customer{data.counts.customers === 1 ? "" : "s"} on file
          {cust ? <> · last import <Ago at={cust.started_at} /> {cust.ok ? <Badge tone="green">OK</Badge> : <Badge tone="red">failed</Badge>}
            {cust.ok && ` (${cust.accepted} of ${cust.total_rows} rows kept)`}</> : " · never imported"}
          {cust && !cust.ok && cust.error && <span className="text-rose-700"> · {cust.error}</span>}
        </div>
      </div>
    </div>
  );
}
