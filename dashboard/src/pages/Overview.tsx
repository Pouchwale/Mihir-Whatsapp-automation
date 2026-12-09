import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, type Overview as OverviewData, type ConversationRow, type HandoverInfo, type InsightFilters } from "../api";
import { AssignBox, ChatPanel, Who } from "../conversation";
import { Badge, Empty, ErrorBox, OUTCOME_TONE, Stat, ago, fmt, usePoll } from "../ui";

// PouchWale colours: blue = the conversation moving, pink = workflows and people, yellow = waiting on
// the customer, orange = something went wrong, green = the status reached them, ink greys = routine.
const OUTCOME_COLORS: Record<string, string> = {
  status_delivered: "#059669", welcome: "#9A9A95", ask_language: "#6B6B67", menu: "#149EDA", contact: "#0E7BAB",
  ask_so: "#3BB1E2", ask_fg: "#FE4587", confirm: "#D9C92A", not_found: "#F3E33F", verify_failed: "#FF561D",
  mismatch: "#DB3E0B", service_down: "#8A2706", rate_limited: "#4A4A4A", bye: "#C9C9C4", custom: "#9CD9EE",
  workflow: "#D52A6C", workflow_ai: "#FF8DB5", agent: "#A81E53", with_agent: "#FFB5D1", repeat_stopped: "#FF8C64",
};
const RANGES: [string, number][] = [["Today", 1], ["7 days", 7], ["30 days", 30], ["90 days", 90]];
const LANGUAGE_NAMES: Record<string, string> = { en: "English", hi: "हिंदी", gu: "ગુજરાતી", "?": "not chosen yet" };

/** The whole point of this page: every number is one row, and you can ask it anything. */
export default function Overview() {
  const [filters, setFilters] = useState<InsightFilters>({ days: 7, sort: "recent", limit: 50, offset: 0 });
  const [search, setSearch] = useState("");
  const ins = usePoll(() => api.insights(filters), 15000, [JSON.stringify(filters)]);
  const ov = usePoll(() => api.overview(), 15000);
  const people = usePoll(() => api.handovers(), 15000);
  const team = usePoll(() => api.team(), 60000);
  const [sel, setSel] = useState<string | null>(null);
  const [assign, setAssign] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [showOrders, setShowOrders] = useState(false);

  /** Any change to a filter starts the list again from the top - page 3 of the old filter is nobody's answer. */
  const set = (patch: InsightFilters) => setFilters((f) => ({ ...f, offset: 0, ...patch }));
  const clear = () => { setSearch(""); setFilters({ days: filters.days, date_from: filters.date_from, date_to: filters.date_to, sort: "recent", limit: 50, offset: 0 }); };
  const active = ["q", "answered", "outcome", "language", "known", "handover", "workflow", "delivered", "problems"]
    .filter((k) => (filters as Record<string, unknown>)[k]).length;

  const heldBy = (phone: string): HandoverInfo | null => (people.data ?? []).find((p) => p.phone === phone) ?? null;
  const refresh = async () => { await ins.reload(); await people.reload(); };

  const run = async (label: string, fn: () => Promise<{ ok: boolean; accepted: number; rejected: number; error: string | null }>) => {
    setBusy(label);
    setMsg(null);
    try {
      const r = await fn();
      setMsg(`${label}: ${r.ok ? "OK" : "FAILED"} — accepted ${r.accepted}, rejected ${r.rejected}${r.error ? ` — ${r.error}` : ""}`);
      await ov.reload();
    } catch (e) {
      setMsg(`${label}: ${(e as Error).message}`);
    } finally {
      setBusy(null);
    }
  };

  const download = async () => {
    setBusy("csv");
    try {
      const blob = await api.insightsCsv(filters);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `conversations-${new Date().toISOString().slice(0, 10)}.csv`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(null);
    }
  };

  if (ins.error || ov.error) return <ErrorBox msg={ins.error || ov.error} />;
  if (!ins.data || !ov.data) return <div className="text-slate-500">Loading…</div>;
  const t = ins.data.totals;
  const h = ov.data.health;
  const c = ov.data.counts;
  const filtered = t.kept !== t.people;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="page-title">Overview</h1>
        <div className="flex flex-wrap items-center gap-1 ml-2">
          {RANGES.map(([label, days]) => (
            <button key={days} onClick={() => set({ days, date_from: "", date_to: "" })}
              className={`btn text-xs ${filters.days === days && !filters.date_from ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>
              {label}
            </button>
          ))}
          <input type="date" className="input text-xs !h-8" value={filters.date_from ?? ""} aria-label="From date"
            onChange={(e) => set({ date_from: e.target.value })} />
          <span className="text-xs text-slate-400">to</span>
          <input type="date" className="input text-xs !h-8" value={filters.date_to ?? ""} aria-label="To date"
            onChange={(e) => set({ date_to: e.target.value })} />
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <button className="btn-ghost" disabled={!!busy} onClick={() => run("Import customers", () => api.importCustomers())}>
            {busy === "Import customers" ? "Importing…" : "Import customers now"}
          </button>
          <button className="btn-primary" disabled={!!busy} onClick={() => run("Refresh orders", () => api.refreshOrders())}>
            {busy === "Refresh orders" ? "Refreshing…" : "Refresh orders now"}
          </button>
        </div>
      </div>
      {msg && <div className="rounded-lg bg-slate-100 text-sm px-3 py-2">{msg}</div>}

      {/* ---- who wrote in, and who answered them ---- */}
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        <Pick label="Customers who wrote in" value={t.people} sub={`${t.messages_in} in · ${t.messages_out} out`}
          on={!filters.answered && !filters.handover} onClick={() => set({ answered: "", handover: "", known: "", delivered: "", problems: "" })} />
        <Pick label="Bot handled it alone" value={t.bot_only} sub="no person, no workflow"
          on={filters.answered === "bot"} onClick={() => set({ answered: filters.answered === "bot" ? "" : "bot" })} />
        <Pick label="Went to a person" value={t.with_person} sub={`${t.with_person_now} still open`} tone={t.with_person ? "violet" : undefined}
          on={filters.answered === "person"} onClick={() => set({ answered: filters.answered === "person" ? "" : "person" })} />
        <Pick label="Through a workflow" value={t.with_workflow} sub={`${ins.data.workflows.length} workflow(s) used`}
          on={filters.answered === "workflow"} onClick={() => set({ answered: filters.answered === "workflow" ? "" : "workflow" })} />
        <Pick label="Got an order status" value={t.delivered} sub="statuses delivered" tone="green"
          on={filters.delivered === "yes"} onClick={() => set({ delivered: filters.delivered === "yes" ? "" : "yes" })} />
        <Pick label="Hit a problem" value={t.problems} sub="not found / not verified" tone={t.problems ? "amber" : undefined}
          on={filters.problems === "yes"} onClick={() => set({ problems: filters.problems === "yes" ? "" : "yes" })} />
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-6 gap-3">
        <Pick label="Not in your customer list" value={t.unknown_numbers} sub={`${t.signed_up} signed up in a workflow`}
          on={filters.known === "no"} onClick={() => set({ known: filters.known === "no" ? "" : "no" })} />
        <Pick label="With a person right now" value={t.with_person_now} sub="bot is quiet for these"
          on={filters.handover === "now"} onClick={() => set({ handover: filters.handover === "now" ? "" : "now" })} />
        <Pick label="Sent a voice note" value={t.voice} sub="in this range" />
        <Stat label="Active sessions" value={c.active_sessions} sub={`within ${ins.data.session_timeout_min} min`} />
        <Stat label="Customers on file" value={c.customers} sub={`sync ${ago(h.last_customer_sync)}`} />
        <button type="button" onClick={() => setShowOrders(true)} title="See which source each order came from"
          className="text-left rounded-xl transition hover:ring-2 hover:ring-slate-200">
          <Stat label="Orders cached" value={c.orders} sub={`${c.distinct_so} SO · ${ago(h.orders_fetched_at)} · by source ›`} tone={h.orders_stale ? "amber" : undefined} />
        </button>
      </div>
      {showOrders && <OrdersBySource data={ov.data} onClose={() => setShowOrders(false)} />}

      {/* ---- charts ---- */}
      <div className="grid lg:grid-cols-3 gap-4">
        <div className="card lg:col-span-2">
          <div className="font-medium mb-2">Who answered, day by day</div>
          <div className="h-64">
            <ResponsiveContainer>
              <BarChart data={ins.data.per_day}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E2E2DE" />
                <XAxis dataKey="date" tick={{ fontSize: 11 }} />
                <YAxis allowDecimals={false} tick={{ fontSize: 11 }} />
                <Tooltip />
                <Legend wrapperStyle={{ fontSize: 11 }} />
                <Bar dataKey="in" name="Customer messages" fill="#F3E33F" />
                <Bar dataKey="bot" name="Bot replies" stackId="out" fill="#149EDA" />
                <Bar dataKey="workflow" name="Workflow replies" stackId="out" fill="#FE4587" />
                <Bar dataKey="person" name="Your team's replies" stackId="out" fill="#FF561D" />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
        <div className="card">
          <div className="font-medium mb-2">What the replies were</div>
          <div className="h-64">
            {ins.data.outcomes.length === 0 ? (
              <div className="text-sm text-slate-500 pt-20 text-center">No replies in this range.</div>
            ) : (
              <ResponsiveContainer>
                <PieChart>
                  <Pie data={ins.data.outcomes} dataKey="count" nameKey="outcome" innerRadius={45} outerRadius={80} paddingAngle={2}>
                    {ins.data.outcomes.map((o) => <Cell key={o.outcome} fill={OUTCOME_COLORS[o.outcome] || "#9A9A95"} />)}
                  </Pie>
                  <Tooltip />
                  <Legend wrapperStyle={{ fontSize: 10 }} />
                </PieChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>
      </div>

      {/* ---- three ways to slice the same people ---- */}
      <div className="grid lg:grid-cols-3 gap-4">
        <Slice title="By workflow" rows={ins.data.workflows.map((w) => ({ key: w.key, label: w.title, people: w.people }))}
          empty="No workflow answered anyone in this range." active={filters.workflow}
          onPick={(k) => set({ workflow: filters.workflow === k ? "" : k })} />
        <Slice title="By person on your team" rows={ins.data.team.map((p) => ({ key: p.key, label: p.key, people: p.people }))}
          empty="No chat was given to a person in this range." active={filters.q}
          onPick={(k) => { setSearch(k); set({ q: filters.q === k ? "" : k }); }} />
        <Slice title="By language" rows={ins.data.languages.map((l) => ({ key: l.key, label: LANGUAGE_NAMES[l.key] || l.key, people: l.people }))}
          empty="Nobody yet." active={filters.language}
          onPick={(k) => set({ language: filters.language === k ? "" : k })} />
      </div>

      {/* ---- the conversations themselves ---- */}
      <div className="card p-0">
        <div className="flex flex-wrap items-center gap-2 px-4 pt-3 pb-2">
          <div className="font-medium text-sm">Conversations</div>
          <div className="text-xs text-slate-500">
            {filtered ? `${t.kept} of ${t.people} numbers match` : `${t.people} numbers`} · {fmt(ins.data.range.from)} → {fmt(ins.data.range.to)}
          </div>
          <div className="ml-auto flex items-center gap-2">
            {active > 0 && <button className="btn-ghost text-xs" onClick={clear}>Clear {active} filter{active === 1 ? "" : "s"}</button>}
            <button className="btn-ghost text-xs" disabled={busy === "csv"} onClick={() => void download()}>
              {busy === "csv" ? "Preparing…" : "Download CSV"}
            </button>
          </div>
        </div>

        <div className="flex flex-wrap gap-2 px-4 pb-3 border-b border-slate-100">
          <form onSubmit={(e) => { e.preventDefault(); set({ q: search.trim() }); }}>
            <input className="input text-sm !h-8 w-56" placeholder="Search number, customer, person…" aria-label="Search conversations"
              value={search} onChange={(e) => setSearch(e.target.value)} onBlur={() => set({ q: search.trim() })} />
          </form>
          <Choose label="Answered by" value={filters.answered ?? ""} onChange={(v) => set({ answered: v })}
            options={[["", "anyone"], ["bot", "the bot only"], ["workflow", "a workflow"], ["person", "a person"], ["ai", "AI (in a workflow)"], ["none", "nobody yet"]]} />
          <Choose label="Ended with" value={filters.outcome ?? ""} onChange={(v) => set({ outcome: v })}
            options={[["", "anything"], ...ins.data.outcomes.map((o) => [o.outcome, `${o.outcome} (${o.count})`] as [string, string])]} />
          <Choose label="Customer" value={filters.known ?? ""} onChange={(v) => set({ known: v })}
            options={[["", "everyone"], ["yes", "in your customer list"], ["no", "not in your list"]]} />
          <Choose label="Hand-over" value={filters.handover ?? ""} onChange={(v) => set({ handover: v })}
            options={[["", "any"], ["now", "with a person now"], ["never", "never left the bot"]]} />
          <Choose label="Language" value={filters.language ?? ""} onChange={(v) => set({ language: v })}
            options={[["", "any"], ...ins.data.languages.map((l) => [l.key, LANGUAGE_NAMES[l.key] || l.key] as [string, string])]} />
          <Choose label="Workflow" value={filters.workflow ?? ""} onChange={(v) => set({ workflow: v })}
            options={[["", "any"], ...ins.data.workflows.map((w) => [w.key, w.title] as [string, string])]} />
          <Choose label="Sort" value={filters.sort ?? "recent"} onChange={(v) => set({ sort: v })}
            options={[["recent", "newest first"], ["oldest", "oldest first"], ["messages", "most messages"], ["delivered", "most statuses"], ["name", "by customer name"]]} />
        </div>

        <div className="overflow-auto">
          {ins.data.rows.length === 0 ? (
            <Empty>{filtered ? "No conversation matches these filters." : "Nobody wrote in during this range."}</Empty>
          ) : (
            <table className="w-full">
              <thead>
                <tr>
                  <th className="th">Phone</th><th className="th">Customer</th><th className="th">Who answered</th>
                  <th className="th">Messages</th><th className="th">Statuses</th><th className="th">Workflow</th>
                  <th className="th">Lang</th><th className="th">First</th><th className="th">Last</th><th className="th"></th>
                </tr>
              </thead>
              <tbody>
                {ins.data.rows.map((r) => (
                  <tr key={r.phone} className="cursor-pointer hover:bg-slate-50" onClick={() => setSel(r.phone)}
                    title={`Open the chat with ${r.phone}`}>
                    <td className="td font-mono text-xs">{r.phone}</td>
                    <td className="td text-sm">
                      {r.name || <span className="text-rose-600">not in your list</span>}
                      {r.signed_up && <span className="ml-1 text-[10px] text-slate-400">signed up</span>}
                    </td>
                    <td className="td text-xs"><AnsweredBy row={r} held={heldBy(r.phone)} /></td>
                    <td className="td text-xs">{r.inbound} in · {r.outbound} out{r.voice ? <span className="text-slate-400"> · 🎤{r.voice}</span> : null}</td>
                    <td className="td text-xs">
                      {r.delivered ? <Badge tone="green">{r.delivered}</Badge> : <span className="text-slate-400">—</span>}
                      {r.problems ? <Badge tone="amber">{r.problems} problem{r.problems === 1 ? "" : "s"}</Badge> : null}
                    </td>
                    <td className="td text-xs">{r.workflow_titles.join(", ") || <span className="text-slate-400">—</span>}</td>
                    <td className="td text-xs">{r.language || "—"}</td>
                    <td className="td text-xs text-slate-500" title={fmt(r.first_at)}>{ago(r.first_at)}</td>
                    <td className="td text-xs text-slate-500" title={fmt(r.last_at)}>
                      {ago(r.last_at)}
                      {r.last_outcome && <div><Badge tone={OUTCOME_TONE[r.last_outcome]}>{r.last_outcome}</Badge></div>}
                    </td>
                    <td className="td text-right text-xs text-brand-700">Open chat</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        {(filters.offset ?? 0) > 0 || t.kept > (filters.offset ?? 0) + ins.data.shown ? (
          <div className="flex items-center gap-2 px-4 py-2 border-t border-slate-100 text-xs">
            <button className="btn-ghost text-xs" disabled={!filters.offset}
              onClick={() => setFilters((f) => ({ ...f, offset: Math.max(0, (f.offset ?? 0) - (f.limit ?? 50)) }))}>Previous</button>
            <span className="text-slate-500">
              {(filters.offset ?? 0) + 1}–{(filters.offset ?? 0) + ins.data.shown} of {t.kept}
            </span>
            <button className="btn-ghost text-xs" disabled={t.kept <= (filters.offset ?? 0) + ins.data.shown}
              onClick={() => setFilters((f) => ({ ...f, offset: (f.offset ?? 0) + (f.limit ?? 50) }))}>Next</button>
          </div>
        ) : null}
      </div>

      {/* ---- the machinery behind it ---- */}
      <div className="grid lg:grid-cols-3 gap-4">
        <div className="card">
          <div className="font-medium mb-2">Data and health</div>
          <div className="space-y-1 text-sm">
            <Line label="Database" value={h.db ? "up" : "down"} tone={h.db ? "green" : "red"} />
            <Line label="Orders cache" value={h.orders_stale ? "stale" : "fresh"} tone={h.orders_stale ? "red" : "green"}
              note={`refresh every ${ov.data.config.order_refresh_minutes} min`} />
            <Line label="Queue" value={String(c.queued)} tone={c.failed_queue ? "red" : undefined}
              note={c.failed_queue ? `${c.failed_queue} failed` : "no failures"} />
            <Line label="Name mismatches" value={String(c.mismatches)} tone={c.mismatches ? "amber" : undefined} />
          </div>
          <div className="font-medium mt-4 mb-1">Last sync runs</div>
          {(["customers", "orders"] as const).map((k) => {
            const r = ov.data!.last_runs[k];
            return (
              <div key={k} className="py-1.5 border-b border-slate-100 last:border-0 text-sm">
                <div className="flex items-center gap-2">
                  <span className="capitalize font-medium">{k}</span>
                  {r ? <Badge tone={r.ok ? "green" : "red"}>{r.ok ? "ok" : "failed"}</Badge> : <Badge>never</Badge>}
                  <span className="ml-auto text-slate-500 text-xs">{r ? fmt(r.finished_at) : ""}</span>
                </div>
                {r && <div className="text-xs text-slate-500 mt-0.5">{r.accepted} accepted, {r.rejected} rejected{r.error ? ` · ${r.error}` : ""}</div>}
              </div>
            );
          })}
        </div>
        <div className="card">
          <div className="font-medium mb-2">Scheduled jobs</div>
          {ov.data.jobs.map((j) => (
            <div key={j.id} className="text-xs text-slate-600 flex gap-2 py-0.5">
              <span className="font-mono">{j.id}</span>
              <span className="ml-auto">{j.next_run ? `next ${ago(j.next_run).replace(" ago", "")}` : "—"}</span>
            </div>
          ))}
          <div className="font-medium mt-4 mb-1">Integrations</div>
          <div className="flex flex-wrap gap-1">
            <Badge tone={ov.data.config.wati_mocked ? "amber" : "green"}>WATI {ov.data.config.wati_mocked ? "mocked" : "live"}</Badge>
            <Badge tone={ov.data.config.openai ? (ov.data.config.openai_paused ? "amber" : "green") : "slate"}>
              OpenAI {ov.data.config.openai ? (ov.data.config.openai_paused ? "failing — using regex" : "on") : "regex fallback"}
            </Badge>
            <Badge tone={ov.data.config.groq ? "green" : "slate"}>Groq {ov.data.config.groq ? "on" : "off"}</Badge>
            <Badge tone={ov.data.config.dropbox ? "green" : "slate"}>Dropbox {ov.data.config.dropbox ? "on" : "local file"}</Badge>
            <Badge tone="blue">orders: {String(ov.data.config.orders_source)}</Badge>
          </div>
        </div>
        <div className="card">
          <div className="font-medium mb-2">Recent alerts</div>
          {ov.data.alerts.length === 0 ? (
            <div className="text-sm text-slate-500">None since start.</div>
          ) : (
            <div className="space-y-2 max-h-72 overflow-auto">
              {[...ov.data.alerts].reverse().map((a, i) => (
                <div key={i} className="text-xs border-l-2 pl-2" style={{ borderColor: a.level === "error" ? "#FF561D" : "#D9C92A" }}>
                  <div className="font-medium">{a.title}</div>
                  <div className="text-slate-500 whitespace-pre-wrap break-words">{a.detail.slice(0, 300)}</div>
                  <div className="text-slate-400">{fmt(a.at)}</div>
                </div>
              ))}
            </div>
          )}
        </div>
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

/** A number that is also a filter: press it and the list below shows exactly those people. */
function Pick({ label, value, sub, tone, on, onClick }: {
  label: string; value: number; sub?: string; tone?: string; on?: boolean; onClick?: () => void;
}) {
  const inner = <Stat label={label} value={value} sub={sub} tone={tone === "violet" ? undefined : tone} />;
  if (!onClick) return inner;
  return (
    <button type="button" onClick={onClick} aria-pressed={!!on} title={`Show only these in the list below`}
      className={`text-left rounded-xl transition ${on ? "ring-2 ring-brand-500" : "hover:ring-2 hover:ring-slate-200"}`}>
      {inner}
    </button>
  );
}

function Slice({ title, rows, empty, active, onPick }: {
  title: string; rows: { key: string; label: string; people: number }[]; empty: string;
  active?: string; onPick: (key: string) => void;
}) {
  return (
    <div className="card">
      <div className="font-medium mb-2 text-sm">{title}</div>
      {rows.length === 0 ? (
        <div className="text-xs text-slate-500">{empty}</div>
      ) : (
        <div className="space-y-1">
          {rows.slice(0, 8).map((r) => (
            <button key={r.key} type="button" onClick={() => onPick(r.key)}
              className={`w-full flex items-center gap-2 rounded px-2 py-1 text-sm text-left hover:bg-slate-50 ${active === r.key ? "bg-brand-50 ring-1 ring-brand-300" : ""}`}>
              <span className="truncate">{r.label}</span>
              <span className="ml-auto text-xs text-slate-500">{r.people}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function AnsweredBy({ row, held }: { row: ConversationRow; held: HandoverInfo | null }) {
  if (held) return <Who info={held} />;
  if (row.answered_by.length === 0) return <span className="text-amber-700">no reply yet</span>;
  return (
    <span className="flex flex-wrap gap-1">
      {row.answered_by.includes("bot") && <Badge tone="blue">bot</Badge>}
      {row.answered_by.includes("workflow") && <Badge tone={row.ai ? "violet" : "blue"}>workflow{row.ai ? " + AI" : ""}</Badge>}
      {row.answered_by.includes("person") && <Badge tone="violet">{row.assignee || "a person"}</Badge>}
    </span>
  );
}

function Choose({ label, value, onChange, options }: {
  label: string; value: string; onChange: (v: string) => void; options: [string, string][];
}) {
  return (
    <label className="flex items-center gap-1 text-xs text-slate-500">
      {label}
      <select className="input text-xs !h-8" value={value} onChange={(e) => onChange(e.target.value)} aria-label={label}>
        {options.map(([v, text]) => <option key={v} value={v}>{text}</option>)}
      </select>
    </label>
  );
}

function Line({ label, value, note, tone }: { label: string; value: string; note?: string; tone?: string }) {
  return (
    <div className="flex items-center gap-2">
      <span className="text-slate-600">{label}</span>
      <Badge tone={tone}>{value}</Badge>
      {note && <span className="ml-auto text-xs text-slate-500">{note}</span>}
    </div>
  );
}

/** "bom-label-sleeve-archived" -> "Label / sleeve - archived": a report id read as words. */
function sourceLabel(name: string): string {
  if (!name) return "Earlier refresh (source not recorded)";
  const words = name.split(/[-_]+/).filter((w) => w && w.toLowerCase() !== "bom");
  const last = (words[words.length - 1] || "").toLowerCase();
  const state = ["open", "archived", "closed", "active"].includes(last) ? words.pop() : "";
  const what = words.map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w)).join(" / ");
  return (what || name) + (state ? ` - ${state}` : "");
}

/** The Orders cached card, opened: what is in the cache by source, and what the last refresh did
 *  with each source's rows - fetched, left out by the row filter, skipped, kept. */
function OrdersBySource({ data, onClose }: { data: OverviewData; onClose: () => void }) {
  const run = data.last_runs.orders;
  const srcs = run?.sources ?? [];
  // the cache in the same order as the URLs; test orders and anything older last
  const at = (n: string) => { const i = srcs.findIndex((s) => s.name === n); return i < 0 ? 999 : i; };
  const now = [...(data.orders_by_source ?? [])].sort((a, b) => Number(a.test) - Number(b.test) || at(a.name) - at(b.name));
  const sum = (k: "fetched" | "left_out" | "skipped" | "older_copy" | "kept") => srcs.reduce((n, s) => n + (s[k] ?? 0), 0);
  const notes = (run?.warnings ?? []).filter((w) => /rows kept|skipped|older copy/.test(w));
  const cell = "px-2 py-1.5 text-right tabular-nums";
  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4" onClick={onClose}>
      <div className="card max-w-3xl w-full max-h-[90vh] overflow-auto space-y-4" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true">
        <div className="flex items-start justify-between gap-3">
          <div>
            <div className="font-display font-black text-2xl">{data.counts.orders} orders cached</div>
            <div className="text-sm text-slate-600">{data.counts.distinct_so} different SO numbers · the bot answers customers from these rows</div>
          </div>
          <button className="btn" onClick={onClose}>Close</button>
        </div>

        <div>
          <div className="font-medium mb-1">In the cache now, by source</div>
          {now.length === 0 ? <Empty>No orders cached yet.</Empty> : (
            <table className="w-full text-sm">
              <thead><tr className="text-left text-slate-500 border-b"><th className="px-2 py-1.5">Source</th><th className={cell}>Rows</th><th className={cell}>SO numbers</th></tr></thead>
              <tbody>
                {now.map((s) => (
                  <tr key={`${s.test}-${s.name}`} className="border-b border-slate-100">
                    <td className="px-2 py-1.5"><div className="font-semibold">{s.test ? "Test orders (Test data page)" : sourceLabel(s.name)}</div>
                      {!s.test && s.name && <div className="text-xs text-slate-500 font-mono">{s.name}</div>}</td>
                    <td className={cell}>{s.rows}</td><td className={cell}>{s.so}</td>
                  </tr>
                ))}
                <tr className="font-bold"><td className="px-2 py-1.5">Total</td><td className={cell}>{data.counts.orders}</td><td className={cell}>{data.counts.distinct_so}</td></tr>
              </tbody>
            </table>
          )}
          <div className="text-xs text-slate-500 mt-1">An SO with items in two sources counts once in the total.</div>
        </div>

        <div>
          <div className="font-medium mb-1">Last refresh {run ? `· ${fmt(run.started_at)}` : ""} {run && <Badge tone={run.ok ? "green" : "red"}>{run.ok ? "OK" : "FAILED"}</Badge>}</div>
          {!run ? <Empty>No refresh has run yet.</Empty> : (
            <>
              {!run.ok && <ErrorBox msg={`${run.error ?? "failed"} - the cache still holds the last good refresh.`} />}
              {srcs.length > 0 ? (
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-slate-500 border-b">
                    <th className="px-2 py-1.5">Source</th><th className={cell}>Fetched</th><th className={cell} title="Left out by the row filter on Data sources">Filtered out</th>
                    <th className={cell} title="Rows with no SO number or no customer">Skipped</th>
                    <th className={cell} title="The same SO + item is also in another report; the open/current copy is kept">Older copy</th><th className={cell}>Kept</th></tr></thead>
                  <tbody>
                    {srcs.map((s) => (
                      <tr key={s.name + s.url} className="border-b border-slate-100">
                        <td className="px-2 py-1.5"><div className="font-semibold">{sourceLabel(s.name)}</div>
                          {s.url && <div className="text-xs text-slate-500 font-mono break-all">{s.url}</div>}</td>
                        <td className={cell}>{s.fetched}</td><td className={cell}>{s.left_out || "-"}</td><td className={cell}>{s.skipped || "-"}</td>
                        <td className={cell}>{s.older_copy || "-"}</td><td className={`${cell} font-bold`}>{s.kept}</td>
                      </tr>
                    ))}
                    <tr className="font-bold"><td className="px-2 py-1.5">Total</td><td className={cell}>{sum("fetched")}</td><td className={cell}>{sum("left_out")}</td>
                      <td className={cell}>{sum("skipped")}</td><td className={cell}>{sum("older_copy")}</td><td className={cell}>{sum("kept")}</td></tr>
                  </tbody>
                </table>
              ) : (
                <div className="text-sm text-slate-600">{run.total_rows} rows fetched, {run.accepted} kept, {run.rejected} skipped. This refresh ran before sources were
                  counted one by one - press "Refresh orders now" to see each source.</div>
              )}
              {notes.length > 0 && <ul className="text-xs text-slate-600 list-disc pl-5 mt-2 space-y-0.5">{notes.map((n) => <li key={n}>{n}</li>)}</ul>}
            </>
          )}
        </div>
        <div className="text-xs text-slate-500">Fetched = rows the URL sent · Filtered out = left out by the row filter (Data sources - Order data) · Skipped = no SO number or no customer, so no customer could ask about it · Older copy = the same SO + item is also in an open report, so that newer row is used · Kept = in the cache.</div>
      </div>
    </div>
  );
}
