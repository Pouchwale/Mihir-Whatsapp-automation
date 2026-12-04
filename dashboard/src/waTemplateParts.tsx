import type { WaTemplate } from "./api";

/** Shared by the WhatsApp templates page and the workflow editor: picking one of
 *  WATI's approved templates, filling its values, and seeing what the customer will get. */

export const CUSTOMER_FIELDS: { key: string; label: string; sample: string }[] = [
  { key: "customer_name", label: "Customer name", sample: "Shree Packaging" },
  { key: "customer_code", label: "Customer code", sample: "C001" },
  { key: "phone", label: "Phone", sample: "919876543210" },
];

export function templateLabel(t: WaTemplate): string {
  return `${t.name}${t.language ? ` (${t.language})` : ""}`;
}

export function TemplateSelect({ templates, value, language, onChange, className = "" }: {
  templates: WaTemplate[]; value: string; language?: string; className?: string;
  onChange: (t: WaTemplate | null) => void;
}) {
  const key = (t: WaTemplate) => `${t.name}|${t.language}`;
  const current = templates.find((t) => t.name === value && (!language || t.language === language))
    ?? templates.find((t) => t.name === value);
  return (
    <select className={`input w-full ${className}`} value={current ? key(current) : value ? "__missing" : ""}
      onChange={(e) => onChange(templates.find((t) => key(t) === e.target.value) ?? null)}>
      <option value="">Choose an approved template…</option>
      {value && !current && <option value="__missing">{value} (not approved / not found)</option>}
      {templates.map((t) => (
        <option key={key(t)} value={key(t)}>{templateLabel(t)} · {t.category.toLowerCase() || "template"}</option>
      ))}
    </select>
  );
}

/** One box per {{value}} of the template. `fields` adds one-click chips that insert a placeholder,
 *  e.g. {customer_name}, filled in per customer when it is sent. */
export function TemplateValues({ tpl, params, onChange, fields = [], hint }: {
  tpl: WaTemplate; params: Record<string, string>; onChange: (p: Record<string, string>) => void;
  fields?: { key: string; label: string }[]; hint?: string;
}) {
  if (!tpl.variables.length) {
    return <p className="text-xs font-semibold text-slate-600">This template has no values to fill in - it is sent as it is.</p>;
  }
  return (
    <div className="space-y-2">
      <div className="text-xs font-extrabold uppercase tracking-[0.04em] text-ink">Values to fill in</div>
      {hint && <p className="text-xs font-semibold text-slate-600">{hint}</p>}
      {tpl.variables.map((v) => (
        <div key={v} className="space-y-1">
          <div className="flex items-center gap-2">
            <span className="font-mono text-xs font-bold w-28 shrink-0 truncate" title={`{{${v}}}`}>{`{{${v}}}`}</span>
            <input className="input flex-1 !h-9" value={params[v] ?? ""} placeholder={`Value for {{${v}}}`}
              onChange={(e) => onChange({ ...params, [v]: e.target.value })} />
          </div>
          {fields.length > 0 && (
            <div className="flex flex-wrap gap-1 pl-[7.5rem]">
              {fields.map((f) => (
                <button key={f.key} type="button" className="badge bg-slate-100 text-ink hover:bg-pw-yellow"
                  onClick={() => onChange({ ...params, [v]: `${params[v] ?? ""}{${f.key}}` })}>+ {f.label}</button>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/** Values with {customer_name} etc. shown as an example customer would see them. */
export function sampleValues(params: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(params)) {
    out[k] = v.replace(/\{([A-Za-z0-9_.]{1,60})\}/g, (m, f: string) =>
      CUSTOMER_FIELDS.find((c) => c.key === f)?.sample ?? m);
  }
  return out;
}

export function fillBody(body: string, params: Record<string, string>): string {
  return body.replace(/\{\{([A-Za-z0-9_]{1,40})\}\}/g, (m, v: string) => (params[v]?.trim() ? params[v] : m));
}

/** What the customer sees, drawn like a WhatsApp chat bubble. */
export function TemplateBubble({ tpl, params = {} }: { tpl: WaTemplate; params?: Record<string, string> }) {
  const body = fillBody(tpl.body, params);
  return (
    <div className="rounded-lg bg-[#efeae2] p-3">
      <div className="bg-white rounded-lg px-3 py-2 shadow-sm max-w-md">
        {tpl.header && tpl.header.type !== "TEXT" && (
          <div className="text-[11px] font-bold text-slate-500 bg-slate-100 rounded px-2 py-3 mb-1 text-center uppercase">
            {tpl.header.type.toLowerCase()} attachment
          </div>
        )}
        {tpl.header?.type === "TEXT" && tpl.header.text && <div className="text-sm font-bold">{tpl.header.text}</div>}
        <div className="text-sm whitespace-pre-wrap break-words">
          {body.split(/(\{\{[A-Za-z0-9_]{1,40}\}\})/g).map((part, i) =>
            /^\{\{.*\}\}$/.test(part)
              ? <span key={i} className="bg-pw-yellow rounded px-0.5 font-mono text-xs">{part}</span>
              : <span key={i}>{part}</span>)}
        </div>
        {tpl.footer && <div className="text-[11px] text-slate-400 mt-1">{tpl.footer}</div>}
      </div>
      {tpl.buttons.length > 0 && (
        <div className="max-w-md mt-1 space-y-1">
          {tpl.buttons.map((b, i) => (
            <div key={i} className="bg-white rounded-lg py-1.5 text-center text-sm font-semibold text-[#027eb5] shadow-sm">
              {b.type === "url" ? "🔗 " : b.type.includes("call") || b.type.includes("phone") ? "📞 " : ""}{b.text}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
