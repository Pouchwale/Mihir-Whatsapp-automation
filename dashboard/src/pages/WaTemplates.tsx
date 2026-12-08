import { useEffect, useMemo, useState } from "react";
import { RefreshCw, Search, Send, Square, Users, X } from "lucide-react";
import { api, system, type WaBroadcast, type WaOrderLine, type WaTemplate } from "../api";
import { Badge, Empty, ErrorBox, fmt, usePoll } from "../ui";
import { TemplateBubble, TemplateValues, guessParams, pickedField, sampleValues, usesOrder } from "../waTemplateParts";

const CATEGORY_TONE: Record<string, string> = { UTILITY: "blue", MARKETING: "violet", AUTHENTICATION: "amber" };
const STATE_TONE: Record<string, string> = { running: "blue", done: "green", stopped: "amber", interrupted: "red" };

/** WATI's Meta-approved templates: see them, send one to a customer, or send one to many.
 *  Templates are created and approved in WATI itself - this page deliberately cannot make them. */
export default function WaTemplates() {
  const [refresh, setRefresh] = useState(0);
  const cat = usePoll(() => api.waTemplates(refresh > 0), 0, [refresh]);
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<{ tpl: WaTemplate; mode: "one" | "many" } | null>(null);
  const [lastBroadcast, setLastBroadcast] = useState(0);

  const all = cat.data?.templates ?? [];
  const approved = all.filter((t) => t.status === "APPROVED");
  const others = all.length - approved.length;
  const shown = approved.filter((t) => !q.trim() || `${t.name} ${t.body} ${t.category}`.toLowerCase().includes(q.trim().toLowerCase()));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="page-title">WhatsApp templates</h1>
          <p className="page-sub max-w-2xl">
            Your Meta-approved templates from WATI. A template is the only message WhatsApp lets you send to a
            customer who has not written in the last 24 hours. New templates are made and approved in WATI
            (Broadcast &rarr; Template messages); they appear here once Meta approves them.
          </p>
        </div>
        <button className="btn-ghost" disabled={cat.loading} onClick={() => setRefresh((n) => n + 1)}>
          <RefreshCw className={`w-4 h-4 ${cat.loading ? "animate-spin" : ""}`} /> Refresh from WATI
        </button>
      </div>

      <ErrorBox msg={cat.error} />
      {cat.data && !cat.data.ok && (
        <div className="card !py-3 text-sm font-semibold bg-orange-50">WATI did not list the templates: {cat.data.detail}</div>
      )}
      {cat.data?.simulated && <div className="card !py-3 text-sm font-semibold bg-pw-yellow">{cat.data.detail}</div>}

      {picked && (
        <SendPanel key={`${picked.tpl.name}-${picked.tpl.language}-${picked.mode}`} tpl={picked.tpl} mode={picked.mode}
          onMode={(mode) => setPicked({ ...picked, mode })} onClose={() => setPicked(null)}
          onStarted={() => setLastBroadcast((n) => n + 1)} />
      )}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
          <input className="input !pl-9 w-72" placeholder="Search templates…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <span className="text-sm font-bold">{approved.length} approved</span>
        {others > 0 && (
          <span className="text-xs font-semibold text-slate-600">
            {others} more in WATI are pending, rejected or paused - they show here once Meta approves them.
          </span>
        )}
      </div>

      {shown.length ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {shown.map((t) => (
            <div key={`${t.id}-${t.name}-${t.language}`}
              className={`card !p-4 flex flex-col gap-3 ${picked?.tpl === t ? "ring-4 ring-pw-pink" : ""}`}>
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <div className="font-mono text-sm font-bold break-all">{t.name}</div>
                  <div className="text-[11px] font-semibold text-slate-600 mt-0.5">
                    {t.language || "language not given"}
                    {t.variables.length ? ` · ${t.variables.length} value${t.variables.length === 1 ? "" : "s"} to fill` : " · no values"}
                  </div>
                </div>
                <div className="flex gap-1 shrink-0">
                  {t.category && <Badge tone={CATEGORY_TONE[t.category] || "slate"}>{t.category.toLowerCase()}</Badge>}
                  {t.quality && t.quality !== "UNKNOWN" && <Badge tone={t.quality === "GREEN" || t.quality === "HIGH" ? "green" : "amber"}>{t.quality.toLowerCase()}</Badge>}
                </div>
              </div>
              <TemplateBubble tpl={t} />
              <div className="flex gap-2 mt-auto">
                <button className="btn-ghost flex-1" onClick={() => { setPicked({ tpl: t, mode: "one" }); window.scrollTo({ top: 0, behavior: "smooth" }); }}>
                  <Send className="w-4 h-4" /> Send to one</button>
                <button className="btn-primary flex-1" onClick={() => { setPicked({ tpl: t, mode: "many" }); window.scrollTo({ top: 0, behavior: "smooth" }); }}>
                  <Users className="w-4 h-4" /> Send to many</button>
              </div>
            </div>
          ))}
        </div>
      ) : (
        !cat.loading && cat.data?.ok && (
          <Empty>{q ? "No approved template matches that search." : "No approved templates in WATI yet. Create one in WATI and wait for Meta's approval, then press Refresh."}</Empty>
        )
      )}

      <Broadcasts reloadKey={lastBroadcast} />
    </div>
  );
}

// ---------------- sending ----------------
/** 98765 43210 / 09876543210 / +91 98765 43210 -> 919876543210; "" when it is not a full number yet. */
function e164(raw: string): string {
  let d = raw.replace(/\D/g, "");
  if (d.length === 11 && d.startsWith("0")) d = d.slice(1);
  if (d.length === 10) d = `91${d}`;
  return d.length === 12 && d.startsWith("91") ? d : "";
}

function orderText(o: WaOrderLine): string {
  return [`SO ${o.so_no}`, o.fg_item_code, o.fg_description, o.real_status && `· ${o.real_status}`].filter(Boolean).join("  ");
}

function SendPanel({ tpl, mode, onMode, onClose, onStarted }: {
  tpl: WaTemplate; mode: "one" | "many"; onMode: (m: "one" | "many") => void; onClose: () => void; onStarted: () => void;
}) {
  const [params, setParams] = useState<Record<string, string>>({});
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const bot = usePoll(() => system.bot(), 0);
  const people = usePoll(() => api.waRecipients(), 0);
  const fieldList = usePoll(() => api.waFields(), 0);
  const fields = fieldList.data ?? null;
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [pasted, setPasted] = useState("");
  const [find, setFind] = useState("");
  // one number: who it is and which of their orders the message is about
  const [mine, setMine] = useState<{ customer: { phone: string; name: string; code: string } | null; orders: WaOrderLine[] } | null>(null);
  const [orderId, setOrderId] = useState<number | null>(null);
  // many: order lines to tick when the values use order details
  const [lines, setLines] = useState<{ orders: WaOrderLine[]; total: number } | null>(null);
  const [ticked, setTicked] = useState<Set<number>>(new Set());

  // values whose name says what they are start with that field picked
  useEffect(() => { if (fields) setParams((p) => ({ ...guessParams(tpl, fields), ...p })); }, [fields, tpl]);

  const needsOrder = usesOrder(params, fields);
  const number = e164(phone);
  useEffect(() => {
    setMine(null); setOrderId(null);
    if (!number) return;
    const t = setTimeout(() => api.waCustomerOrders(number).then((r) => {
      setMine(r);
      if (r.orders.length === 1) setOrderId(r.orders[0].id);
    }).catch(() => setMine(null)), 250);
    return () => clearTimeout(t);
  }, [number]);
  useEffect(() => {
    if (mode !== "many" || !needsOrder) return;
    let stale = false;  // every line comes back now, so a slow older search must not overwrite a newer one
    setLines(null);
    const t = setTimeout(() => api.waOrders(find).then((r) => { if (!stale) setLines(r); })
      .catch((e) => { if (!stale) setErr((e as Error).message); }), 250);
    return () => { stale = true; clearTimeout(t); };
  }, [mode, needsOrder, find]);

  const gaps = tpl.variables.filter((v) => !params[v]?.trim());
  const pastedList = pasted.split(/[\s,;]+/).map((s) => s.trim()).filter((s) => s.replace(/\D/g, "").length >= 8);
  const recipients = [...new Set([...chosen, ...pastedList])];
  const filtered = useMemo(() => (people.data ?? []).filter((p) =>
    !find.trim() || `${p.name} ${p.code} ${p.phone}`.toLowerCase().includes(find.trim().toLowerCase())), [people.data, find]);
  const offline = bot.data?.mode === "offline";
  const testNumbers = bot.data?.test_numbers ?? [];
  const order = mine?.orders.find((o) => o.id === orderId) ?? null;
  const real: Record<string, string> = mode === "one" && mine?.customer
    ? { customer_name: mine.customer.name, customer_code: mine.customer.code, phone: mine.customer.phone,
        ...(order ? { so_no: order.so_no, po_no: order.po_no, fg_item_code: order.fg_item_code,
          fg_description: order.fg_description, real_status: order.real_status } : {}) }
    : {};
  const tickedReach = (lines?.orders ?? []).filter((o) => ticked.has(o.id)).reduce((n, o) => n + (o.numbers ?? 0), 0);
  // a picked detail this customer / order does not have (e.g. no item description)
  const labelOf = (k: string) => [...(fields?.customer ?? []), ...(fields?.order ?? [])].find((f) => f.key === k)?.label ?? k;
  const emptyReal = Object.keys(real).length ? tpl.variables.filter((v) => {
    const f = pickedField(params[v]);
    return f && f in real && !real[f].trim();
  }) : [];
  const blockOne = busy || !number || gaps.length > 0 || (needsOrder && !orderId) || emptyReal.length > 0;

  const run = async (fn: () => Promise<string>) => {
    setBusy(true); setMsg(null); setErr(null);
    try { setMsg(await fn()); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const sendOne = () => run(async () => (await api.waSend(phone, { name: tpl.name, language: tpl.language, params }, needsOrder ? orderId : null)).detail);
  const sendMany = () => {
    const count = needsOrder ? `${ticked.size} order line${ticked.size === 1 ? "" : "s"} (${tickedReach} number${tickedReach === 1 ? "" : "s"})`
      : `${recipients.length} number${recipients.length === 1 ? "" : "s"}`;
    const note = offline ? `\n\nThe bot is OFFLINE: only your test numbers will get it; everyone else is skipped.` : "";
    if (!confirm(`Send “${tpl.name}” to ${count}?${note}\n\nEach one is a paid WhatsApp conversation.`)) return;
    run(async () => {
      if (needsOrder) await api.waBroadcast({ name: tpl.name, language: tpl.language, params }, [], [...ticked]);
      else await api.waBroadcast({ name: tpl.name, language: tpl.language, params }, recipients);
      onStarted();
      setChosen(new Set()); setPasted(""); setTicked(new Set());
      return "Started. Progress shows under Broadcasts below - you can leave this page.";
    });
  };
  const toggle = (p: string) => setChosen((s) => { const n = new Set(s); n.has(p) ? n.delete(p) : n.add(p); return n; });
  const tick = (id: number) => setTicked((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });

  return (
    <div className="card space-y-4 border-pw-pink">
      <div className="flex flex-wrap items-center gap-3">
        <div className="font-display font-black uppercase text-xl leading-none">Send <span className="font-mono normal-case">{tpl.name}</span></div>
        <div className="flex rounded-lg border-2 border-ink overflow-hidden text-sm font-bold">
          {(["one", "many"] as const).map((m) => (
            <button key={m} className={`px-3 py-1 ${mode === m ? "bg-pw-yellow" : "bg-white hover:bg-slate-50"}`} onClick={() => onMode(m)}>
              {m === "one" ? "To one number" : "To many customers"}</button>
          ))}
        </div>
        <button className="btn-ghost ml-auto" onClick={onClose}><X className="w-4 h-4" /> Close</button>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <div className="space-y-4">
          <TemplateValues tpl={tpl} params={params} onChange={setParams} pick={fields}
            hint={fields ? "Pick what goes in each value - it is filled in from each customer's own details and order. Choose “Type it myself” for fixed text." : undefined} />

          {mode === "one" ? (
            <div className="space-y-2">
              <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Customer</div>
              <input className="input w-full" list="wa-customers" placeholder="Type a name or a number, e.g. 9876543210"
                value={phone} onChange={(e) => {
                  const v = e.target.value;
                  const hit = (people.data ?? []).find((p) => `${p.name} · ${p.phone}` === v);
                  setPhone(hit ? hit.phone : v);
                }} />
              <datalist id="wa-customers">
                {(people.data ?? []).slice(0, 1000).map((p) => <option key={p.phone} value={`${p.name} · ${p.phone}`} />)}
              </datalist>
              {number && mine && (mine.customer
                ? <p className="text-xs font-bold text-green-800">{mine.customer.name}{mine.customer.code ? ` (${mine.customer.code})` : ""} - {mine.orders.length} order line{mine.orders.length === 1 ? "" : "s"}</p>
                : <p className="text-xs font-bold text-orange-800">This number is not in your customer list{needsOrder ? ", so it has no orders to send about" : " - customer details stay empty"}.</p>)}
              {needsOrder && mine?.customer && (
                <div className="space-y-1">
                  <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Which order</div>
                  {mine.orders.length ? (
                    <select className="input w-full" value={orderId ?? ""} onChange={(e) => setOrderId(e.target.value ? Number(e.target.value) : null)}>
                      <option value="">Choose the order line this message is about…</option>
                      {mine.orders.map((o) => <option key={o.id} value={o.id}>{orderText(o)}</option>)}
                    </select>
                  ) : <p className="text-xs font-bold text-orange-800">No orders for this customer in the order table right now.</p>}
                </div>
              )}
              <button className="btn-primary" disabled={blockOne} onClick={sendOne}><Send className="w-4 h-4" /> Send</button>
              <p className="text-xs font-semibold text-slate-600">A send you make here goes out even while the bot is offline.</p>
            </div>
          ) : needsOrder ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Order lines ({ticked.size} ticked)</div>
                <div className="flex gap-2 text-xs font-bold">
                  <button className="underline" onClick={() => setTicked(new Set([...ticked, ...(lines?.orders ?? []).filter((o) => o.numbers).map((o) => o.id)]))}>
                    Tick all {find ? "found" : "shown"} ({(lines?.orders ?? []).filter((o) => o.numbers).length})</button>
                  <button className="underline" onClick={() => setTicked(new Set())}>Clear</button>
                </div>
              </div>
              <p className="text-xs font-semibold text-slate-600">The values use order details, so you choose order lines: each one goes to its customer's number(s) with that order's details.</p>
              <input className="input w-full !h-9" placeholder="Find by customer, SO, item or status…" value={find} onChange={(e) => setFind(e.target.value)} />
              <div className="border-2 border-ink rounded-lg max-h-72 overflow-y-auto">
                {(lines?.orders ?? []).map((o) => (
                  <label key={o.id} className={`flex items-center gap-2 px-3 py-1.5 border-b border-slate-200 text-sm ${o.numbers ? "cursor-pointer hover:bg-slate-50" : "opacity-50"}`}
                    title={o.numbers ? "" : "No WhatsApp number in the customer list for this customer"}>
                    <input type="checkbox" disabled={!o.numbers} checked={ticked.has(o.id)} onChange={() => tick(o.id)} />
                    <span className="flex-1 min-w-0">
                      <span className="font-bold">{o.customer_name || "(no customer)"}</span>
                      <span className="block text-xs text-slate-600 truncate">{orderText(o)}</span>
                    </span>
                    <span className="text-[11px] text-slate-600 whitespace-nowrap">{o.numbers ? `${o.numbers} number${o.numbers === 1 ? "" : "s"}` : "no number"}</span>
                  </label>
                ))}
                {!lines?.orders.length && <div className="px-3 py-4 text-sm text-slate-600">{lines ? "No order lines found." : "Loading…"}</div>}
              </div>
              {lines && lines.orders.length > 0 && (
                <p className="text-[11px] font-semibold text-slate-600">
                  {find ? `${lines.total} line${lines.total === 1 ? "" : "s"} found.` : `All ${lines.total} lines shown.`}</p>
              )}
            </div>
          ) : (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Customers ({chosen.size} ticked)</div>
                <div className="flex gap-2 text-xs font-bold">
                  <button className="underline" onClick={() => setChosen(new Set([...chosen, ...filtered.map((p) => p.phone)]))}>Tick all {find ? "found" : ""} ({filtered.length})</button>
                  <button className="underline" onClick={() => setChosen(new Set())}>Clear</button>
                </div>
              </div>
              <input className="input w-full !h-9" placeholder="Find by name, code or number…" value={find} onChange={(e) => setFind(e.target.value)} />
              <div className="border-2 border-ink rounded-lg max-h-60 overflow-y-auto">
                {filtered.slice(0, 500).map((p) => (
                  <label key={p.phone} className="flex items-center gap-2 px-3 py-1.5 border-b border-slate-200 text-sm cursor-pointer hover:bg-slate-50">
                    <input type="checkbox" checked={chosen.has(p.phone)} onChange={() => toggle(p.phone)} />
                    <span className="font-bold truncate flex-1">{p.name || "(no name)"}</span>
                    <span className="text-xs text-slate-600">{p.code}</span>
                    <span className="font-mono text-xs">{p.phone}</span>
                  </label>
                ))}
                {!filtered.length && <div className="px-3 py-4 text-sm text-slate-600">{people.loading ? "Loading…" : "No customers found."}</div>}
              </div>
              <div className="text-xs font-extrabold uppercase tracking-[0.04em] pt-1">Or paste numbers</div>
              <textarea className="input w-full" rows={2} placeholder="One per line, or separated by commas" value={pasted} onChange={(e) => setPasted(e.target.value)} />
            </div>
          )}
        </div>

        <div className="space-y-3">
          <div className="text-xs font-extrabold uppercase tracking-[0.04em]">What the customer sees</div>
          <TemplateBubble tpl={tpl} params={sampleValues(params, real)} />
          <p className="text-[11px] font-semibold text-slate-600">
            {Object.keys(real).length ? "With this customer's real details." : "With example details - each customer gets their own."}
          </p>
          {mode === "many" && (
            <>
              {offline ? (
                <div className="rounded-xl border-2 border-ink bg-pw-yellow px-3 py-2 text-sm font-bold">
                  The bot is OFFLINE: a broadcast reaches only the test numbers{testNumbers.length ? ` (${testNumbers.join(", ")})` : " (none set)"}. Everyone else is skipped.
                </div>
              ) : (
                <div className="rounded-xl border-2 border-ink bg-orange-50 px-3 py-2 text-sm font-semibold">
                  The bot is LIVE: every ticked {needsOrder ? "order's customer" : "customer"} gets this message. Send yourself a test first{needsOrder ? " (To one number, with a test customer from Data → Test data)" : ""}.
                </div>
              )}
              {!needsOrder && (
                <div className="flex flex-wrap gap-2 items-center">
                  <input className="input w-48 !h-9" placeholder="Test to my number" value={phone} onChange={(e) => setPhone(e.target.value)} />
                  <button className="btn-ghost" disabled={busy || !number || gaps.length > 0}
                    title="Customer details are filled in from this number's customer record, if it has one"
                    onClick={sendOne}>Send a test</button>
                </div>
              )}
              <button className="btn-primary w-full" disabled={busy || gaps.length > 0 || (needsOrder ? !ticked.size : !recipients.length)} onClick={sendMany}>
                <Users className="w-4 h-4" /> {needsOrder
                  ? `Send about ${ticked.size} order line${ticked.size === 1 ? "" : "s"} (${tickedReach} number${tickedReach === 1 ? "" : "s"})`
                  : `Send to ${recipients.length} number${recipients.length === 1 ? "" : "s"}`}</button>
            </>
          )}
          {gaps.length > 0 && (
            <p className="text-xs font-bold text-orange-800">Choose what goes in {gaps.map((g) => `{{${g}}}`).join(", ")} to send.</p>
          )}
          {mode === "one" && emptyReal.length > 0 && (
            <p className="text-xs font-bold text-orange-800">
              {emptyReal.map((v) => `{{${v}}} (${labelOf(pickedField(params[v]))})`).join(", ")} would be empty for this
              {order ? " order" : " customer"} - pick something else or “Type it myself”.</p>
          )}
          {mode === "one" && needsOrder && number && mine?.customer && !orderId && mine.orders.length > 0 && (
            <p className="text-xs font-bold text-orange-800">Choose which order this message is about.</p>
          )}
          {msg && <div className="rounded-lg bg-green-50 border-2 border-green-700 px-3 py-2 text-sm font-bold text-green-800">{msg}</div>}
          <ErrorBox msg={err} />
        </div>
      </div>
    </div>
  );
}

// ---------------- broadcast history ----------------
function Broadcasts({ reloadKey }: { reloadKey: number }) {
  const list = usePoll(() => api.waBroadcasts(), 4000, [reloadKey]);
  const [open, setOpen] = useState<number | null>(null);
  const rows = list.data ?? [];
  if (!rows.length) return null;
  return (
    <div className="card !p-0 overflow-hidden">
      <div className="px-5 py-3 font-display font-black uppercase text-xl leading-none">Broadcasts</div>
      <table className="w-full">
        <thead><tr><th className="th">Started</th><th className="th">Template</th><th className="th">Progress</th><th className="th">State</th><th className="th"></th></tr></thead>
        <tbody>
          {rows.map((b) => (
            <BroadcastRow key={b.id} b={b} open={open === b.id} onToggle={() => setOpen(open === b.id ? null : b.id)} onChanged={list.reload} />
          ))}
        </tbody>
      </table>
    </div>
  );
}

function BroadcastRow({ b, open, onToggle, onChanged }: { b: WaBroadcast; open: boolean; onToggle: () => void; onChanged: () => void }) {
  const done = b.sent + b.failed + b.skipped;
  const pct = b.total ? Math.round((done / b.total) * 100) : 0;
  return (
    <>
      <tr>
        <td className="td text-xs">{fmt(b.created_at)}<div className="text-slate-600">{b.created_by}</div></td>
        <td className="td font-mono text-xs">{b.template}</td>
        <td className="td min-w-[220px]">
          <div className="h-2.5 rounded-full bg-slate-200 overflow-hidden border border-ink"><div className="h-full bg-pw-pink" style={{ width: `${pct}%` }} /></div>
          <div className="text-xs font-semibold mt-1">{b.sent} sent · {b.failed} failed · {b.skipped} skipped · of {b.total}</div>
        </td>
        <td className="td"><Badge tone={STATE_TONE[b.status] || "slate"}>{b.status}</Badge></td>
        <td className="td text-right whitespace-nowrap">
          {b.status === "running" && (
            <button className="btn-ghost !h-8 text-xs" onClick={async () => { await api.waBroadcastStop(b.id); onChanged(); }}><Square className="w-3 h-3" /> Stop</button>
          )}
          <button className="btn-ghost !h-8 text-xs ml-1" onClick={onToggle}>{open ? "Hide" : "Details"}</button>
        </td>
      </tr>
      {open && <tr><td colSpan={5} className="td bg-slate-50"><BroadcastDetail id={b.id} /></td></tr>}
    </>
  );
}

function BroadcastDetail({ id }: { id: number }) {
  const d = usePoll(() => api.waBroadcastDetail(id), 5000, [id]);
  const [onlyProblems, setOnlyProblems] = useState(false);
  useEffect(() => { if (d.data && d.data.failed + d.data.skipped > 0) setOnlyProblems(true); }, [d.data?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const results = (d.data?.results ?? []).filter((r) => !onlyProblems || r.state !== "sent");
  return (
    <div className="space-y-2">
      <div className="text-xs font-semibold">Values: {Object.entries(d.data?.params ?? {}).map(([k, v]) => `{{${k}}} = ${v}`).join(" · ") || "none"}</div>
      <label className="text-xs font-bold flex items-center gap-1"><input type="checkbox" checked={onlyProblems} onChange={(e) => setOnlyProblems(e.target.checked)} /> Only failed and skipped</label>
      <div className="max-h-64 overflow-y-auto">
        {results.map((r, i) => (
          <div key={i} className="flex gap-3 text-xs py-1 border-b border-slate-200">
            <span className="font-mono w-28">{r.phone}</span>
            <span className="w-40 truncate font-semibold">{r.name}</span>
            {r.so_no && <span className="font-mono w-20">SO {r.so_no}</span>}
            <Badge tone={r.state === "sent" ? "green" : r.state === "skipped" ? "amber" : "red"}>{r.state}</Badge>
            <span className="text-slate-700">{r.error}</span>
          </div>
        ))}
        {!results.length && <div className="text-xs text-slate-600">{d.loading ? "Loading…" : "Nothing to show."}</div>}
      </div>
    </div>
  );
}
