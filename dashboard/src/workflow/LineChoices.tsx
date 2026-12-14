import { useState, type ReactNode } from "react";
import type { Lang } from "../api";
import type { I18n, WfNode, WorkflowDoc } from "./types";

/** One made-up order, so every choice shows what a customer would read. */
export const SAMPLE_ROW: Record<string, string> = {
  so_no: "34544", po_no: "PO-118", fg_item_code: "FGLA17235", fg_description: "Mixed Berries label",
  real_status: "Wait (since 6 Dec 2026, 4:56 PM)", customer_name: "Sharma Traders", customer_code: "C102",
};

export function fillLine(line: string, row: Record<string, string>): string {
  return line.replace(/\{([a-z0-9_.]+)\}/gi, (whole, k: string) => row[k] ?? whole);
}

export type Preset = { label: string; line: string };

/** Ready-made lines as cards, each with what the customer reads, plus "Write my own" with blanks. */
export function LineChoices({ label, value, presets, onChange, fields, sample = SAMPLE_ROW, max = 200 }: {
  label: string; value: string; presets: Preset[]; onChange: (line: string) => void;
  fields: { name: string; label: string }[]; sample?: Record<string, string>; max?: number;
}) {
  const matched = presets.find((p) => p.line === value);
  const [own, setOwn] = useState(!matched);
  const custom = own || !matched;
  const add = (name: string) => onChange(`${value.trimEnd()} {${name}}`.trim());
  return (
    <fieldset className="space-y-1">
      <legend className="text-xs font-medium text-slate-600 mb-1">{label}</legend>
      {presets.map((p) => {
        const on = !custom && p.line === value;
        return (
          <label key={p.label} className={`flex gap-2 items-start rounded-md border px-2 py-1.5 cursor-pointer ${on ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
            <input type="radio" className="mt-0.5" checked={on} onChange={() => { setOwn(false); onChange(p.line); }} aria-label={p.label} />
            <span className="min-w-0">
              <span className="block text-xs font-semibold">{p.label}</span>
              <span className="block text-[11px] text-slate-500 truncate">{p.line ? fillLine(p.line, sample) : "Nothing"}</span>
            </span>
          </label>
        );
      })}
      <label className={`flex gap-2 items-start rounded-md border px-2 py-1.5 cursor-pointer ${custom ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
        <input type="radio" className="mt-0.5" checked={custom} onChange={() => setOwn(true)} aria-label="Write my own" />
        <span className="block text-xs font-semibold">Write my own</span>
      </label>
      {custom && (
        <div className="space-y-1 pl-1">
          <input className="input w-full font-mono text-xs" value={value} maxLength={max} aria-label={`${label}: your own line`}
            placeholder="e.g. SO {so_no} · {fg_item_code}" onChange={(e) => onChange(e.target.value)} />
          <div className="flex flex-wrap gap-1">
            {fields.map((f) => (
              <button key={f.name} type="button" className="btn-ghost normal-case font-mono text-[10px] px-1.5 py-0.5"
                title={`Add ${f.label}`} onClick={() => add(f.name)}>{`{${f.name}}`}</button>
            ))}
          </div>
          <div className="text-[11px] text-slate-500">Customer reads: <span className="text-slate-800">{fillLine(value, sample) || "-"}</span></div>
        </div>
      )}
    </fieldset>
  );
}

/** Steps whose answer is an order, and the names later steps can use for it. */
export function orderAnswers(doc: WorkflowDoc): { store: string; title: string; picked: boolean }[] {
  // only answers that are an order: an SO / PO / item check, or a pick from a list of orders - a
  // customer-code check or a customer list has no SO or status to show
  const ordersStep = (from?: string) => {
    const step = doc.nodes.find((d) => d.type === "data" && d.store === from);
    return !!step && (step.source ?? "orders") === "orders";
  };
  return doc.nodes.filter((n) => n.type === "question" && (n.store ?? "").trim()
    && ((n.validate?.type === "lookup" && ["so", "po", "fg"].includes(String(n.validate?.source ?? "")))
      || (n.input?.kind === "data_list" && ordersStep(n.input?.from))))
    .map((n) => ({ store: n.store as string, title: n.title || (n.store as string), picked: n.input?.kind === "data_list" }));
}

function replies(s: string, picked: boolean): { label: string; text: Required<I18n> }[] {
  const st = (word: string) => `${word}: *{${s}_status}*`;
  const three = (head: string) => ({ en: `${head}${st("Status")}`, hi: `${head}${st("स्टेटस")}`, gu: `${head}${st("સ્ટેટસ")}` });
  const out = [
    { label: "Status only", text: three("") },
    { label: "Short", text: { en: `*SO {${s}_so}* - {${s}_status}`, hi: `*SO {${s}_so}* - {${s}_status}`, gu: `*SO {${s}_so}* - {${s}_status}` } },
    { label: "With item", text: three(`*SO {${s}_so} · {${s}_items}*\n`) },
  ];
  if (picked) out.splice(3, 0, { label: "With item and description", text: three(`*SO {${s}_so} · {${s}_items}*\n{${s}_fg_description}\n`) });
  return out;
}

/** The reply after an order is checked: ready-made in three languages, or written in the box above. */
export function OrderReplyChoices({ node, doc, lang, set }: {
  node: WfNode; doc: WorkflowDoc; lang: Lang; set: (p: Partial<WfNode>) => void;
}) {
  const answers = orderAnswers(doc);
  const [store, setStore] = useState(() => answers.find((a) => JSON.stringify(node.text ?? {}).includes(`{${a.store}_`))?.store ?? answers[0]?.store ?? "");
  const chosen = answers.find((a) => a.store === store) ?? answers[0];
  if (!chosen) return null;
  const s = chosen.store;
  const sample: Record<string, string> = {
    [`${s}_so`]: SAMPLE_ROW.so_no, [`${s}_items`]: SAMPLE_ROW.fg_item_code, [`${s}_po`]: SAMPLE_ROW.po_no,
    [`${s}_status`]: SAMPLE_ROW.real_status, [`${s}_fg_description`]: SAMPLE_ROW.fg_description, [s]: SAMPLE_ROW.so_no,
    [`${s}_reply`]: `*SO ${SAMPLE_ROW.so_no} · ${SAMPLE_ROW.fg_item_code}* - ${SAMPLE_ROW.real_status}`,
  };
  const options = replies(s, chosen.picked);
  const current = (node.text ?? {})[lang] ?? node.text?.en ?? "";
  const on = options.find((o) => o.text.en === (node.text?.en ?? ""));
  const follow = `{${s}_reply}`;
  const follows = (node.text?.en ?? "").trim() === follow;
  return (
    <div className="space-y-1.5 rounded-lg border border-slate-200 p-2">
      <div className="flex items-center gap-2">
        <span className="text-xs font-medium text-slate-600">Order reply</span>
        {answers.length > 1 && (
          <select className="input text-xs py-0.5 ml-auto" value={s} aria-label="Order from" onChange={(e) => setStore(e.target.value)}>
            {answers.map((a) => <option key={a.store} value={a.store}>{a.title} ({a.store})</option>)}
          </select>
        )}
      </div>
      <FollowsDisplay on={follows} what="The checked order"
        onChange={(yes) => set({ text: yes ? { en: follow, hi: follow, gu: follow } : { ...options[1].text } })}>
        <OwnReply options={options} on={on} current={current} sample={sample} s={s} picked={chosen.picked} set={set} />
      </FollowsDisplay>
    </div>
  );
}

function OwnReply({ options, on, current, sample, s, picked, set }: {
  options: { label: string; text: Required<I18n> }[]; on: { label: string; text: Required<I18n> } | undefined;
  current: string; sample: Record<string, string>; s: string; picked: boolean; set: (p: Partial<WfNode>) => void;
}) {
  return (
    <div className="space-y-1.5">
      <div className="grid grid-cols-1 gap-1">
        {options.map((o) => (
          <label key={o.label} className={`flex gap-2 items-start rounded-md border px-2 py-1.5 cursor-pointer ${on === o ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
            <input type="radio" className="mt-0.5" checked={on === o} onChange={() => set({ text: { ...o.text } })} aria-label={o.label} />
            <span className="min-w-0">
              <span className="block text-xs font-semibold">{o.label}</span>
              <span className="block text-[11px] text-slate-500 whitespace-pre-line">{fillLine(o.text.en, sample).replace(/\*/g, "")}</span>
            </span>
          </label>
        ))}
        <label className={`flex gap-2 items-start rounded-md border px-2 py-1.5 ${!on ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
          <input type="radio" className="mt-0.5" checked={!on} readOnly aria-label="Write my own" />
          <span className="min-w-0">
            <span className="block text-xs font-semibold">Write my own</span>
            <span className="block text-[11px] text-slate-500">Type it in the box above, with {`{${s}_so}`} {`{${s}_items}`} {`{${s}_po}`} {`{${s}_status}`}{picked ? ` {${s}_fg_description}` : ""}</span>
          </span>
        </label>
      </div>
      {!on && current && (
        <div className="text-[11px] text-slate-500">Customer reads: <span className="text-slate-800 whitespace-pre-line">{fillLine(current, sample).replace(/\*/g, "")}</span></div>
      )}
      <div className="text-[11px] text-slate-500">A ready-made reply fills English, हिंदी and ગુજરાતી at once; you can still change the words after.</div>
    </div>
  );
}

/** "Uses Order display" or "Use my own for this step": the step follows the Order display page unless
 *  the owner chooses to word it here. */
export function FollowsDisplay({ on, onChange, what, children }: {
  on: boolean; onChange: (on: boolean) => void; what: string; children: ReactNode;
}) {
  return (
    <div className="space-y-1.5">
      <label className={`flex gap-2 items-start rounded-md border px-2 py-1.5 cursor-pointer ${on ? "border-brand-500 bg-brand-50" : "border-slate-200"}`}>
        <input type="radio" className="mt-0.5" checked={on} onChange={() => onChange(true)} aria-label="Uses Order display" />
        <span className="min-w-0">
          <span className="block text-xs font-semibold">Uses Order display</span>
          <span className="block text-[11px] text-slate-500">{what} reads as set on the <a className="underline" href="/admin/status-names" target="_blank" rel="noreferrer">Order display</a> page, in every language.</span>
        </span>
      </label>
      {on ? (
        <button type="button" className="text-[11px] text-slate-500 underline" onClick={() => onChange(false)}>Use my own for this step</button>
      ) : (
        <div className="space-y-1.5 rounded-md border border-slate-200 p-2">
          <div className="text-[11px] font-semibold text-slate-600">My own for this step</div>
          {children}
        </div>
      )}
    </div>
  );
}
