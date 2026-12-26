import { useState } from "react";
import { Moon, RotateCcw, Send } from "lucide-react";
import { nightDigest, type AutoUpdateConfig, type WaTemplate } from "../api";
import { Label } from "../auth";
import { Ago, Badge, Empty, ErrorBox, usePoll } from "../ui";
import { TemplateBubble, TemplateSelect, TemplateValues } from "../waTemplateParts";

/** The values a digest template can be filled with. */
const DIGEST_FIELDS = [
  { key: "customer_name", label: "Customer name" },
  { key: "count", label: "How many lines" },
  { key: "lines", label: "The order lines" },
  { key: "customer_code", label: "Customer code" },
];
const LINE_FIELDS = [
  { key: "so_no", label: "SO" }, { key: "po_no", label: "PO" }, { key: "fg_item_code", label: "Item code" },
  { key: "fg_description", label: "Description" }, { key: "real_status", label: "Status" },
];
const SAMPLE_LINES = [
  { so_no: "33794", po_no: "PO-1182", fg_item_code: "FGLA19106", fg_description: "250g zipper pouch", real_status: "QC done" },
  { so_no: "34366", po_no: "PO-1190", fg_item_code: "FGLA17310", fg_description: "Label roll", real_status: "Ready for dispatch" },
  { so_no: "34568", po_no: "PO-1204", fg_item_code: "FGLA17310", fg_description: "Label roll", real_status: "In production" },
];

function sampleRows(fmt: string): string[] {
  const one = (v: Record<string, string>) => fmt.replace(/\{([a-z_]+)\}/g, (m, k: string) => v[k] ?? m);
  return SAMPLE_LINES.map((v, i) => `${i + 1}) ${one(v)}`);
}
const sampleLines = (fmt: string) => sampleRows(fmt).join("  ");
const buttonOf = (t: WaTemplate | null) => t?.buttons?.find((b) => (b.type || "quick_reply").replace("-", "_").startsWith("quick") && b.text)?.text ?? "";

/** The digest's own settings, saved with the rest of the auto-update settings. */
export function DigestSettings({ cfg, set, errors, templates, clock, picker }: {
  cfg: AutoUpdateConfig; set: (p: Partial<AutoUpdateConfig>) => void; errors: Record<string, string>;
  templates: WaTemplate[]; clock: (hhmm: string) => string; picker: React.ReactNode;
}) {
  const tpl = templates.find((t) => t.name === cfg.digest_template && (!cfg.digest_language || t.language === cfg.digest_language))
    ?? templates.find((t) => t.name === cfg.digest_template) ?? null;
  const sample: Record<string, string> = {};
  for (const [k, v] of Object.entries(cfg.digest_params ?? {})) {
    sample[k] = v.replace("{customer_name}", "Shree Packaging Pvt Ltd").replace("{customer_code}", "C-104")
      .replace("{count}", "3").replace("{lines}", sampleLines(cfg.digest_line || ""));
  }
  const usable = cfg.mode === "auto" && cfg.hours_on;
  const button = buttonOf(tpl);
  return (
    <div className="rounded-xl border-2 border-ink p-3 space-y-3 bg-indigo-50/40">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Label><Moon className="w-4 h-4 inline -mt-0.5" /> 6. Night digest</Label>
        <label className="flex items-center gap-2 font-bold cursor-pointer">
          <input type="checkbox" className="w-5 h-5" checked={cfg.digest_on} onChange={(e) => set({ digest_on: e.target.checked })} />
          {cfg.digest_on ? "On" : "Off"}
        </label>
      </div>
      <p className="text-xs text-slate-600">
        Between {clock(cfg.hours_from)} and {clock(cfg.hours_to)} every change still goes out at once, one message per
        order line. What changes outside those hours is kept, and the customers ticked here get it all in <b>one</b> message
        at the digest time. Customers not ticked get the night's changes one by one at {clock(cfg.hours_from)}, as before.
      </p>
      {!usable && <p className="text-xs font-semibold text-amber-700">It works with "Automatically" under When to send, and the sending hours switched on.</p>}
      {errors.digest_on && <div className="text-xs text-rose-600">{errors.digest_on}</div>}

      <div className="grid lg:grid-cols-2 gap-4">
        <div className="space-y-3">
          <div>
            <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Digest template</div>
            <TemplateSelect templates={templates} value={cfg.digest_template} language={cfg.digest_language}
              className={errors.digest_template ? "border-rose-400" : ""}
              onChange={(t) => set(t ? { digest_template: t.name, digest_language: t.language } : { digest_template: "", digest_language: "" })} />
            {errors.digest_template && <div className="text-xs text-rose-600 mt-1">{errors.digest_template}</div>}
          </div>
          {tpl && (
            <div>
              <TemplateValues tpl={tpl} params={cfg.digest_params ?? {}} fields={DIGEST_FIELDS}
                onChange={(digest_params) => set({ digest_params })}
                hint={button ? `This template has the button "${button}": the order lines are sent, one per line, when the customer taps it. {count} is how many there are.`
                  : "Put {lines} where the order lines go, {count} for how many there are."} />
              {errors.digest_params && <div className="text-xs text-rose-600 mt-1">{errors.digest_params}</div>}
            </div>
          )}
          <div>
            <div className="text-xs font-extrabold uppercase tracking-[0.04em]">How each order line reads</div>
            <input className="input w-full !h-9 font-mono text-xs" value={cfg.digest_line}
              onChange={(e) => set({ digest_line: e.target.value })} />
            <div className="flex flex-wrap gap-1 mt-1">
              {LINE_FIELDS.map((f) => (
                <button key={f.key} type="button" className="badge bg-slate-100 text-ink hover:bg-pw-yellow"
                  onClick={() => set({ digest_line: `${cfg.digest_line}{${f.key}}` })}>+ {f.label}</button>
              ))}
            </div>
            <p className="text-xs text-slate-500 mt-1">
              {button
                ? `After a tap on "${button}" each order goes on its own line, with its status at that moment.`
                : "WhatsApp allows no line break inside a template value, so here the lines are numbered one after another (about 15 fit; more end with \"… and 8 more\"). For one order per line, use a digest template with a quick-reply button such as \"See my updates\"."}
            </p>
          </div>
          {button && (
            <div>
              <div className="text-xs font-extrabold uppercase tracking-[0.04em]">First line of the list</div>
              <input className="input w-full !h-9" value={cfg.digest_list_title ?? ""} placeholder="YOUR ORDER UPDATES:"
                onChange={(e) => set({ digest_list_title: e.target.value })} />
            </div>
          )}
          <div className="flex flex-wrap items-center gap-2 font-semibold">
            Send the digest at
            <input type="time" className={`input w-28 !h-8 ${errors.digest_time ? "border-rose-400" : ""}`} value={cfg.digest_time}
              onChange={(e) => set({ digest_time: e.target.value })} />
            India time
          </div>
          {errors.digest_time && <div className="text-xs text-rose-600">{errors.digest_time}</div>}
          {picker}
        </div>
        <div className="space-y-2">
          <div className="text-xs font-extrabold uppercase tracking-[0.04em]">What the customer gets (example)</div>
          {tpl ? <TemplateBubble tpl={tpl} params={sample} /> : <Empty>Choose the digest template to see the message.</Empty>}
          {button && (
            <>
              <div className="text-xs font-extrabold uppercase tracking-[0.04em] pt-2">After the customer taps "{button}"</div>
              <pre className="whitespace-pre-wrap text-sm bg-white rounded-xl border-2 border-ink p-3 font-sans">
                {[cfg.digest_list_title || "YOUR ORDER UPDATES:", ...sampleRows(cfg.digest_line || "")].join("\n")}
              </pre>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

/** Lines waiting for the next digest, per customer, and the digests already sent. */
export function DigestActivity({ clock, time }: { clock: (hhmm: string) => string; time: string }) {
  const q = usePoll(() => nightDigest.get(), 10000);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const waiting = q.data?.waiting ?? [];
  const recent = q.data?.recent ?? [];
  if (!q.data?.on && !recent.length) return null;
  const send = async (phone = "", retry = false) => {
    if (!confirm(phone ? `Send this customer's digest now?` : `Send every waiting digest now (${waiting.length} customer(s))?`)) return;
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await nightDigest.send(phone, retry);
      setMsg(r.broadcast_id ? "Sent. The result is in the list below." : "Nothing was waiting.");
      await q.reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="card space-y-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="font-display font-black uppercase text-lg leading-none">Night digest</div>
          <p className="text-xs text-slate-600 mt-1">Goes out by itself at {clock(time)} India time. Each customer gets one message.</p>
        </div>
        <div className="flex gap-2">
          <button className="btn-primary" disabled={busy || !waiting.length} onClick={() => send()}><Send className="w-4 h-4" /> Send now</button>
          {recent.some((r) => r.failed) && (
            <button className="btn-ghost" disabled={busy} onClick={() => send("", true)}><RotateCcw className="w-4 h-4" /> Try failed again</button>
          )}
        </div>
      </div>
      <ErrorBox msg={err || q.error} />
      {msg && <p className="font-semibold text-slate-700">{msg}</p>}
      <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Waiting for the next digest ({waiting.length})</div>
      {waiting.length === 0 ? <Empty>Nothing waiting: no digest customer's order changed outside the sending hours.</Empty> : (
        <div className="space-y-2">
          {waiting.map((w) => (
            <details key={w.phone} className="rounded-lg border-2 border-ink/20 p-2">
              <summary className="cursor-pointer flex flex-wrap items-center gap-2">
                <b>{w.name || "(no name)"}</b><span className="font-mono text-xs text-slate-500">+{w.phone}</span>
                <Badge tone="blue">{w.lines} line{w.lines === 1 ? "" : "s"}</Badge>
                {w.error && <span className="text-xs text-rose-600">{w.error}</span>}
                <button className="ml-auto text-xs underline" disabled={busy} onClick={(e) => { e.preventDefault(); send(w.phone); }}>Send this one now</button>
              </summary>
              {w.text && <pre className="mt-2 whitespace-pre-wrap text-xs bg-white rounded p-2 border border-slate-200">{w.text}</pre>}
              {w.tap && <>
                <div className="text-[11px] font-bold uppercase mt-2">After a tap on "{w.button}"</div>
                <pre className="whitespace-pre-wrap text-xs bg-white rounded p-2 border border-slate-200">{w.tap}</pre>
              </>}
            </details>
          ))}
        </div>
      )}
      {recent.length > 0 && (
        <>
          <div className="text-xs font-extrabold uppercase tracking-[0.04em]">Sent</div>
          <table className="w-full">
            <thead><tr><th className="th">When</th><th className="th">Customer</th><th className="th">Lines</th><th className="th">Result</th></tr></thead>
            <tbody>
              {recent.flatMap((r) => r.numbers.map((n) => (
                <tr key={`${r.id}-${n.phone}`}>
                  <td className="td text-xs text-slate-500"><Ago at={r.at} /></td>
                  <td className="td"><b>{n.name || "(no name)"}</b> <span className="font-mono text-xs text-slate-500">+{n.phone}</span></td>
                  <td className="td">{n.lines}</td>
                  <td className="td text-xs">{n.state === "sent" ? <Badge tone="green">sent</Badge>
                    : <span className="text-rose-700">{n.state}: {n.error}</span>}</td>
                </tr>
              )))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}
