import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Save, Send, Trash2 } from "lucide-react";
import { api, autoUpdates, type AutoUpdateConfig, type AutoUpdateItem, type WaFields } from "../api";
import { Label } from "../auth";
import { Badge, Empty, ErrorBox, fmt, usePoll } from "../ui";
import { TemplateBubble, TemplateSelect, TemplateValues, guessParams, sampleValues } from "../waTemplateParts";

const STATUS: Record<AutoUpdateItem["status"], { label: string; tone: string }> = {
  sent: { label: "sent", tone: "green" },
  held: { label: "waiting for you", tone: "amber" },
  queued: { label: "in the daily send", tone: "blue" },
  replaced: { label: "replaced by a newer change", tone: "slate" },
  discarded: { label: "discarded", tone: "slate" },
  no_number: { label: "not sent", tone: "slate" },
  repeat: { label: "already sent", tone: "slate" },
  failed: { label: "failed", tone: "red" },
};
const SEND_TONE: Record<string, string> = { sent: "text-emerald-700", failed: "text-rose-700", skipped: "text-slate-500" };

/** When an order line's status (or another watched column) changes at an order refresh, its customer
 *  gets an approved WhatsApp template. Settings, the updates waiting for a person, and what was sent. */
export default function AutoUpdates() {
  const data = usePoll(() => autoUpdates.get(), 10000);
  const cat = usePoll(() => api.waApproved(), 0);
  const fieldsQ = usePoll(() => api.waFields(), 0);
  const [cfg, setCfg] = useState<AutoUpdateConfig | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [ticked, setTicked] = useState<Set<number>>(new Set());

  const saved = data.data?.config ?? null;
  useEffect(() => { if (saved && cfg === null) setCfg(saved); }, [saved, cfg]);
  const templates = cat.data?.templates ?? [];
  const fields: WaFields | null = fieldsQ.data;
  const tpl = cfg ? templates.find((t) => t.name === cfg.template && (!cfg.language || t.language === cfg.language))
    ?? templates.find((t) => t.name === cfg.template) ?? null : null;
  const dirty = !!cfg && !!saved && JSON.stringify(cfg) !== JSON.stringify(saved);
  const items = data.data?.items ?? [];
  const waiting = data.data?.waiting ?? [];
  const held = waiting.filter((i) => i.status === "held");
  const queued = waiting.filter((i) => i.status === "queued");
  const watchable = data.data?.watchable ?? [];
  const preview = useMemo(() => (cfg ? sampleValues(cfg.params) : {}), [cfg]);

  if (!cfg) return <div className="space-y-4"><h1 className="page-title">Order auto-updates</h1><ErrorBox msg={data.error} /></div>;
  const set = (p: Partial<AutoUpdateConfig>) => { setCfg({ ...cfg, ...p }); setMsg(null); };

  const save = async () => {
    setBusy(true); setMsg(null); setErr(null); setErrors({});
    try {
      const r = await autoUpdates.save(cfg);
      if (r.ok) { setCfg(r.config); setMsg("Saved. It applies from the next order refresh."); await data.reload(); }
      else { setErrors(r.errors); setMsg("Please fix the marked parts. Nothing was saved."); }
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const act = async (kind: "send" | "discard", ids: number[]) => {
    if (!ids.length) return;
    if (kind === "discard" && !confirm(`Discard ${ids.length} update(s)? These customers will not be messaged about them.`)) return;
    if (kind === "send" && !confirm(`Send ${ids.length} update(s) to their customers now?`)) return;
    setBusy(true); setErr(null);
    try {
      const r = kind === "send" ? await autoUpdates.send(ids) : await autoUpdates.discard(ids);
      setMsg(`${kind === "send" ? "Sending" : "Discarded"} ${r.count} update(s).`);
      setTicked(new Set());
      await data.reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="page-title">Order auto-updates</h1>
        <p className="page-sub max-w-3xl">
          When an order line changes at the order refresh (for example its Real status moves to "Ready for dispatch"),
          the customer gets one of your approved WhatsApp templates about it: at once, when you send it, or once a
          day, as you choose under "When to send". Changing a test order on
          the <Link className="underline" to="/test-data">Test data</Link> page counts as a change too, so you can try it
          with your own number.
        </p>
      </div>
      <ErrorBox msg={err || data.error || cat.error} />
      {msg && <p className="text-sm font-semibold text-slate-700">{msg}</p>}

      {held.length > 0 && (
        <div className="card space-y-3 border-amber-300 bg-amber-50">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="font-display font-black uppercase text-lg leading-none">Waiting for you: {held.length}</div>
              <p className="text-sm font-semibold text-slate-700 mt-1">
                No customer has been messaged about these yet. Check them, then send or discard. Each one says why it
                is waiting.
              </p>
            </div>
            <div className="flex gap-2">
              <button className="btn-primary" disabled={busy} onClick={() => act("send", ticked.size ? [...ticked] : held.map((h) => h.id))}>
                <Send className="w-4 h-4" /> Send {ticked.size ? `${ticked.size} ticked` : "all"}</button>
              <button className="btn-ghost" disabled={busy} onClick={() => act("discard", ticked.size ? [...ticked] : held.map((h) => h.id))}>
                <Trash2 className="w-4 h-4" /> Discard {ticked.size ? `${ticked.size} ticked` : "all"}</button>
            </div>
          </div>
          <UpdateTable items={held} ticked={ticked} onTick={setTicked} />
        </div>
      )}

      {queued.length > 0 && (
        <div className="card space-y-3 border-sky-300 bg-sky-50">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div className="font-display font-black uppercase text-lg leading-none">
                In the next daily send ({saved?.daily_time} India time): {queued.length}</div>
              <p className="text-sm font-semibold text-slate-700 mt-1">
                A line that changes again before then gets one message with its latest details; one that changes
                back to how it was gets none.
              </p>
            </div>
            <div className="flex gap-2">
              <button className="btn-primary" disabled={busy} onClick={() => act("send", queued.map((q) => q.id))}>
                <Send className="w-4 h-4" /> Send all now</button>
              <button className="btn-ghost" disabled={busy} onClick={() => act("discard", queued.map((q) => q.id))}>
                <Trash2 className="w-4 h-4" /> Discard all</button>
            </div>
          </div>
          <UpdateTable items={queued} />
        </div>
      )}

      {/* ---------------- settings ---------------- */}
      <div className="card space-y-4 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="font-display font-black uppercase text-lg leading-none">Settings</div>
          <label className="flex items-center gap-2 font-bold cursor-pointer">
            <input type="checkbox" className="w-5 h-5" checked={cfg.enabled} onChange={(e) => set({ enabled: e.target.checked })} />
            {cfg.enabled ? "On: updates are sent" : "Off: nothing is sent"}
          </label>
        </div>

        <div className="grid lg:grid-cols-2 gap-5">
          <div className="space-y-4">
            <div>
              <Label>1. Send when these change</Label>
              <div className="flex flex-wrap gap-x-4 gap-y-1 mt-1">
                {watchable.map((w) => (
                  <label key={w.key} className="flex items-center gap-2 font-semibold cursor-pointer">
                    <input type="checkbox" checked={cfg.watch.includes(w.key)}
                      onChange={(e) => set({ watch: e.target.checked ? [...cfg.watch, w.key] : cfg.watch.filter((x) => x !== w.key) })} />
                    {w.label}
                  </label>
                ))}
              </div>
              <label className="flex items-center gap-2 font-semibold cursor-pointer mt-2">
                <input type="checkbox" checked={cfg.new_lines} onChange={(e) => set({ new_lines: e.target.checked })} />
                Also when a new order line appears (e.g. "Order received")
              </label>
              {errors.watch && <div className="text-xs text-rose-600 mt-1">{errors.watch}</div>}
            </div>

            <div>
              <Label>2. WhatsApp template to send</Label>
              <TemplateSelect templates={templates} value={cfg.template} language={cfg.language} className={errors.template ? "border-rose-400" : ""}
                onChange={(t) => set(t ? { template: t.name, language: t.language, params: fields ? guessParams(t, fields) : {} }
                  : { template: "", language: "", params: {} })} />
              {errors.template && <div className="text-xs text-rose-600 mt-1">{errors.template}</div>}
              {cat.data?.simulated && <p className="text-xs text-slate-500 mt-1">{cat.data.detail}</p>}
            </div>

            {tpl && (
              <div>
                <TemplateValues tpl={tpl} params={cfg.params} pick={fields} onChange={(params) => set({ params })}
                  hint="Each value is filled in from the order line that changed and its customer." />
                {errors.params && <div className="text-xs text-rose-600 mt-1">{errors.params}</div>}
              </div>
            )}

            <div>
              <Label>3. When to send</Label>
              <div className="space-y-1 mt-1">
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.mode === "auto"} onChange={() => set({ mode: "auto" })} />
                  <span>Automatically, as soon as the change is noticed (at each order refresh).</span>
                </label>
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.mode === "manual"} onChange={() => set({ mode: "manual" })} />
                  <span>Manually: every change waits at the top of this page until you send or discard it.</span>
                </label>
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.mode === "daily"} onChange={() => set({ mode: "daily" })} />
                  <span className="flex flex-wrap items-center gap-2">Once a day at
                    <input type="time" className={`input w-28 !h-8 ${errors.daily_time ? "border-rose-400" : ""}`} value={cfg.daily_time}
                      onChange={(e) => set({ mode: "daily", daily_time: e.target.value })} />
                    India time: the day's changes go out together, one message per order line.</span>
                </label>
              </div>
              {errors.mode && <div className="text-xs text-rose-600 mt-1">{errors.mode}</div>}
              {errors.daily_time && <div className="text-xs text-rose-600 mt-1">{errors.daily_time}</div>}
            </div>

            <div>
              <Label>4. Who gets them</Label>
              <div className="space-y-1 mt-1">
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.audience === "test"} onChange={() => set({ audience: "test" })} />
                  <span>Test numbers only, while you try it out: the test numbers in <Link className="underline" to="/settings">Settings</Link> and
                    your <Link className="underline" to="/test-data">Test data</Link> customers.</span>
                </label>
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.audience === "selected"} onChange={() => set({ audience: "selected" })} />
                  <span>Only the customers I pick below: they get every update of their own orders.</span>
                </label>
                <label className="flex items-start gap-2 font-semibold cursor-pointer">
                  <input type="radio" className="mt-1" checked={cfg.audience === "everyone"} onChange={() => set({ audience: "everyone" })} />
                  <span>Every customer whose order changed. WhatsApp charges for each template message.</span>
                </label>
              </div>
              {errors.audience && <div className="text-xs text-rose-600 mt-1">{errors.audience}</div>}
              {cfg.audience === "selected" && (
                <CustomerPicker value={cfg.customers} onChange={(customers) => set({ customers })} error={errors.customers} />
              )}
            </div>

            <div>
              <Label>5. Safety limit</Label>
              <div className="flex items-center gap-2 mt-1 font-semibold">
                Hold for me when more than
                <input type="number" min={1} max={5000} className={`input w-24 !h-9 ${errors.max_batch ? "border-rose-400" : ""}`}
                  value={cfg.max_batch} onChange={(e) => set({ max_batch: Number(e.target.value) })} />
                lines change in one refresh
              </div>
              <p className="text-xs text-slate-500 mt-1">
                Many changes at once usually means a wrong file or a renamed column. Nothing is sent then: you get an
                email and the updates wait at the top of this page.
              </p>
              {errors.max_batch && <div className="text-xs text-rose-600 mt-1">{errors.max_batch}</div>}
            </div>
          </div>

          <div className="space-y-2">
            <Label>What the customer gets (example)</Label>
            {tpl ? <TemplateBubble tpl={tpl} params={preview} /> : <Empty>Choose a template to see the message.</Empty>}
            <p className="text-xs text-slate-500">
              Never sent: the first order import (there is nothing to compare with yet), the same change twice in a
              day, and orders whose customer has no number on the customer list. While the bot is Offline, only test
              numbers get them.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button className="btn-primary" disabled={busy || !dirty} onClick={save}><Save className="w-4 h-4" /> Save</button>
          {dirty && <button className="btn-ghost" disabled={busy} onClick={() => { setCfg(saved); setErrors({}); }}>Undo changes</button>}
          {!dirty && <span className="text-xs text-slate-500 flex items-center gap-1"><Check className="w-3.5 h-3.5" /> Saved</span>}
        </div>
      </div>

      {/* ---------------- the log ---------------- */}
      <div className="card space-y-3">
        <div className="font-display font-black uppercase text-lg leading-none">Latest updates</div>
        {items.length === 0 ? <Empty>No order changes yet.</Empty> : <UpdateTable items={items} />}
      </div>
    </div>
  );
}

/** Tick the customers who get auto-updates. Searchable; the ticked ones stay listed first. */
function CustomerPicker({ value, onChange, error }: { value: string[]; onChange: (v: string[]) => void; error?: string }) {
  const list = usePoll(() => api.waRecipients(), 0);
  const [find, setFind] = useState("");
  const all = list.data ?? [];
  const picked = new Set(value);
  const q = find.trim().toLowerCase();
  const digits = q.replace(/\D/g, "");
  const shown = all
    .filter((c) => !q || c.name.toLowerCase().includes(q) || c.code.toLowerCase().includes(q) || (digits !== "" && c.phone.includes(digits)))
    .sort((a, b) => Number(picked.has(b.phone)) - Number(picked.has(a.phone)));
  const toggle = (phone: string) => onChange(picked.has(phone) ? value.filter((p) => p !== phone) : [...value, phone]);
  const unknown = value.filter((p) => !all.some((c) => c.phone === p));
  return (
    <div className="mt-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-extrabold uppercase tracking-[0.04em]">Customers ({value.length} ticked)</span>
        {value.length > 0 && <button className="text-xs underline" onClick={() => onChange([])}>Clear</button>}
      </div>
      <input className={`input w-full !h-9 ${error ? "border-rose-400" : ""}`} placeholder="Find by name, code or number…"
        value={find} onChange={(e) => setFind(e.target.value)} />
      <div className="border-2 border-ink rounded-lg max-h-64 overflow-y-auto">
        {shown.map((c) => (
          <label key={c.phone} className="flex items-center gap-2 px-3 py-1.5 border-b border-slate-200 text-sm cursor-pointer hover:bg-slate-50">
            <input type="checkbox" checked={picked.has(c.phone)} onChange={() => toggle(c.phone)} />
            <span className="flex-1 min-w-0 truncate"><b>{c.name || "(no name)"}</b>{c.code && <span className="text-xs text-slate-600"> · {c.code}</span>}</span>
            <span className="text-[11px] text-slate-600 font-mono">+{c.phone}</span>
          </label>
        ))}
        {!shown.length && <div className="px-3 py-4 text-sm text-slate-600">{list.data ? "No customer found." : "Loading…"}</div>}
      </div>
      {unknown.length > 0 && (
        <p className="text-xs text-amber-700">{unknown.length} ticked number(s) are no longer on the customer list: +{unknown.join(", +")}</p>
      )}
      {error && <div className="text-xs text-rose-600">{error}</div>}
    </div>
  );
}

function UpdateTable({ items, ticked, onTick }: {
  items: AutoUpdateItem[]; ticked?: Set<number>; onTick?: (s: Set<number>) => void;
}) {
  const tick = (id: number, on: boolean) => {
    if (!ticked || !onTick) return;
    const n = new Set(ticked);
    if (on) n.add(id); else n.delete(id);
    onTick(n);
  };
  return (
    <div className="overflow-x-auto">
      <table className="w-full">
        <thead><tr>
          {onTick && <th className="th w-8"></th>}
          <th className="th">When</th><th className="th">Order line</th><th className="th">What changed</th>
          <th className="th">Result</th>
        </tr></thead>
        <tbody>
          {items.map((i) => (
            <tr key={i.id}>
              {onTick && <td className="td"><input type="checkbox" checked={ticked?.has(i.id) ?? false} onChange={(e) => tick(i.id, e.target.checked)} /></td>}
              <td className="td text-xs text-slate-500 whitespace-nowrap">{fmt(i.at)}<div>{i.source}</div></td>
              <td className="td text-sm">
                <span className="font-mono">SO {i.so_no}</span>{i.fg_item_code && <span className="font-mono text-xs"> · {i.fg_item_code}</span>}
                <div className="text-xs text-slate-600">{i.customer_name || "-"}</div>
              </td>
              <td className="td text-sm">
                {i.is_new ? <span className="font-semibold">New order line</span> : i.changes.map((c) => (
                  <div key={c.field}><span className="text-xs text-slate-500">{c.label}: </span>
                    <span className="line-through text-slate-400">{c.old || "(empty)"}</span> &rarr; <b>{c.new || "(empty)"}</b></div>
                ))}
              </td>
              <td className="td text-sm">
                <Badge tone={STATUS[i.status]?.tone ?? "slate"}>{STATUS[i.status]?.label ?? i.status}</Badge>
                {i.sends.map((s) => (
                  <div key={s.phone} className={`text-xs ${SEND_TONE[s.state] ?? ""}`}>
                    {s.state} &middot; {s.name || s.phone}{s.error && <span className="text-slate-500"> - {s.error}</span>}
                  </div>
                ))}
                {i.detail && <div className="text-xs text-slate-500 max-w-xs">{i.detail}</div>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
