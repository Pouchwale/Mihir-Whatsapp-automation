import { useState } from "react";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type ConversationRow, type HandoverInfo } from "../api";
import { AssignBox, ChatPanel } from "../conversation";
import { Badge, Empty, ErrorBox, Stat, ago, fmt, usePoll } from "../ui";

const RANGES: [string, number][] = [["Today", 1], ["7 days", 7], ["30 days", 30], ["90 days", 90]];
const PAGE = 20;

/** Workflows only: who went through a workflow, which workflows they used, and their recent chats.
 *  The order-status bot's own numbers (orders, customers on file, statuses delivered, sync runs) are
 *  not shown here; Data sources and Browse data still have them. */
export default function Overview() {
  const [days, setDays] = useState(7);
  const [shown, setShown] = useState(PAGE);
  const [sel, setSel] = useState<string | null>(null);
  const [assign, setAssign] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  // answered=workflow keeps only numbers a workflow replied to; 500 is the server's page limit
  const ins = usePoll(() => api.insights({ days, answered: "workflow", sort: "recent", limit: 500, offset: 0 }), 15000, [days]);
  const wfs = usePoll(() => api.workflows(), 30000);
  const people = usePoll(() => api.handovers(), 15000);
  const team = usePoll(() => api.team(), 60000);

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

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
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
        <div className="px-4 pt-3 pb-2 font-medium text-sm">Workflows</div>
        {table.length === 0 ? (
          <Empty>No workflows yet. <Link to="/workflows" className="text-brand-700 underline">Create one</Link>.</Empty>
        ) : (
          <div className="overflow-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th className="th">Name</th><th className="th">State</th><th className="th">People</th>
                  <th className="th">Messages</th><th className="th">Went to a person</th><th className="th">Last used</th><th className="th"></th>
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
                    <td className="td text-sm">{w.messages}</td>
                    <td className="td text-sm">{w.handed || <span className="text-slate-400">—</span>}</td>
                    <td className="td text-xs text-slate-500" title={fmt(w.last)}>{w.last ? ago(w.last) : "not in this range"}</td>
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
                    <td className="td text-xs text-slate-500" title={fmt(r.last_at)}>{ago(r.last_at)}</td>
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
