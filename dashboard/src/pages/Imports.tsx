import { useEffect, useMemo, useRef, useState } from "react";
import { api, ConnField, Connections, CustomerTest, Preview } from "../api";
import { Choice, ColumnPicker, Num, ResultBox, Row, Secret, SourceCard, Text } from "../ConnectionFields";
import { Badge, Empty, ErrorBox, fmt, usePoll } from "../ui";

type Tab = "history" | "orders" | "customers";

const COLUMN_LABELS: Record<string, string> = {
  so_no: "Order number (SO)", po_no: "Customer PO number", fg_item_code: "Item code (FG)",
  fg_description: "Item description (shown to the customer)",
  customer_name: "Customer name", customer_code: "Customer code",
  connection_status: "Connection status (internal)", real_status: "Real status (sent to customer)",
};

/** One of the bot's own columns on the Match the columns list. */
interface StdColumn {
  key: string;
  label: string;
  /** cannot be removed (only the WhatsApp number) */
  locked?: boolean;
  /** said while it is not matched: what the bot can no longer do without it */
  withoutIt?: string;
}

/** A column the owner added: `key` is what a workflow reads, and is kept when the label changes. */
export interface CustomColumn { key: string; label: string; header: string }

/** Match the columns, the same on both tabs: the bot's own columns (every one removable except the
 *  WhatsApp number), then the owner's own. A removed column is offered again under "Add a column",
 *  and while one the bot relies on is missing, the page says what that costs. */
function ColumnMatcher({ standard, get, set, custom, setCustom, headers, errors, customError }: {
  standard: StdColumn[];
  get: (key: string) => string;
  set: (key: string, header: string) => void;
  custom: CustomColumn[];
  setCustom: (next: CustomColumn[]) => void;
  headers: string[];
  errors?: Record<string, string | undefined>;
  customError?: string;
}) {
  // Rows the owner has just put back but not matched yet: without this they would vanish again
  // the moment they were added, since an unmatched column is otherwise not listed.
  const [opened, setOpened] = useState<string[]>([]);
  const shown = standard.filter((c) => c.locked || get(c.key).trim() || opened.includes(c.key));
  const offered = standard.filter((c) => !shown.includes(c));
  const missing = standard.filter((c) => c.withoutIt && !get(c.key).trim());
  const setOne = (i: number, patch: Partial<CustomColumn>) =>
    setCustom(custom.map((c, n) => (n === i ? { ...c, ...patch } : c)));

  return (
    <div className="space-y-2">
      {shown.map((c) => (
        <div key={c.key} data-column={c.key} className="grid grid-cols-[1fr_1fr_auto] gap-2 items-start">
          <div className="text-sm pt-2">{c.label}{c.locked && <span className="text-rose-600"> *</span>}</div>
          <div>
            <ColumnPicker value={get(c.key)} headers={headers} onChange={(v) => set(c.key, v)}
              required={c.locked} error={errors?.[c.key]} />
          </div>
          {c.locked ? <span className="w-8" /> : (
            <button type="button" className="btn-ghost !h-8 !w-8 !px-0 text-rose-600 mt-0.5" title={`Remove ${c.label}`}
              aria-label={`Remove ${c.label}`}
              onClick={() => { set(c.key, ""); setOpened((o) => o.filter((x) => x !== c.key)); }}>✕</button>
          )}
        </div>
      ))}

      {custom.length > 0 && (
        <div className="pt-1 text-[11px] font-medium uppercase tracking-wide text-slate-400">Your own columns</div>
      )}
      {custom.map((c, i) => (
        <div key={i} data-column={`own-${i + 1}`} className="grid grid-cols-[1fr_1fr_auto] gap-2 items-start">
          <div>
            <input className={`input w-full text-sm ${!c.label.trim() ? "border-rose-400" : ""}`} value={c.label}
              placeholder="Name it, e.g. Delivery date" aria-label={`Name of your column ${i + 1}`}
              onChange={(e) => setOne(i, { label: e.target.value })} />
            {c.key && <div className="text-[10px] text-slate-400 mt-0.5">in a workflow: <span className="font-mono">{`{${c.key}}`}</span></div>}
          </div>
          <div>
            <ColumnPicker value={c.header} headers={headers} onChange={(v) => setOne(i, { header: v })} required />
          </div>
          <button type="button" className="btn-ghost !h-8 !w-8 !px-0 text-rose-600 mt-0.5"
            title={`Remove ${c.label || "this column"}`} aria-label={`Remove ${c.label || `your column ${i + 1}`}`}
            onClick={() => setCustom(custom.filter((_, n) => n !== i))}>✕</button>
        </div>
      ))}
      {customError && <div className="text-xs text-rose-600">{customError}</div>}

      <select className="input text-sm w-full" value="" aria-label="Add a column"
        onChange={(e) => {
          const v = e.target.value;
          if (v === "__own__") setCustom([...custom, { key: "", label: "", header: "" }]);
          else if (v) setOpened((o) => [...o, v]);
        }}>
        <option value="">+ Add a column…</option>
        {offered.map((c) => <option key={c.key} value={c.key}>{c.label}</option>)}
        <option value="__own__">Your own column (any other column in your table)…</option>
      </select>

      {missing.length > 0 && (
        <div className="rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 text-[11px] text-amber-900 space-y-0.5">
          {missing.map((c) => <div key={c.key}>Without <b>{c.label}</b>: {c.withoutIt}</div>)}
        </div>
      )}
    </div>
  );
}

/** How an order is known to be a customer's. Shown on both tabs, because both data sets need the
 *  column it names. */
function MatchBy({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="rounded-md border border-slate-200 bg-slate-50 p-2 space-y-1">
      <label className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-medium">Match orders to customers by</span>
        <select className="input text-sm" value={value} onChange={(e) => onChange(e.target.value)}
          aria-label="Match orders to customers by">
          <option value="name">Customer name (exactly the same on both)</option>
          <option value="code">Customer code (the same code on both)</option>
        </select>
      </label>
      <div className="text-[11px] text-slate-500">
        This is what stops one customer seeing another&apos;s orders, so the column it names has to be matched on
        both tabs - Order data (PPC) and Customer Excel (SAP). A blank name or code never matches anything.
      </div>
    </div>
  );
}

const WITHOUT_SO = "the order-status bot cannot look an order up. Workflows can still use your other columns.";
const WITHOUT_STATUS = "there is no status to tell a customer.";
const withoutLink = (what: string, other: string) =>
  `orders are matched to customers by ${what}, so no customer will see an order. Match it, or match orders by ${other}.`;

export default function Imports() {
  const [tab, setTab] = useState<Tab>("history");
  return (
    <div className="space-y-4">
      <div>
        <h1 className="page-title">Data sources</h1>
        <p className="text-sm text-slate-500">Where the bot gets its two data sets, and every import it has run. Changes here apply straight away — no restart.</p>
      </div>
      <div className="flex flex-wrap gap-1">
        {([["history", "Import history"], ["orders", "Order data (PPC)"], ["customers", "Customer Excel (SAP)"]] as const).map(([k, label]) => (
          <button key={k} onClick={() => setTab(k)} className={`btn ${tab === k ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`}>{label}</button>
        ))}
      </div>
      {tab === "history" && <><BackupCard /><History /></>}
      {tab === "orders" && <OrdersConnection />}
      {tab === "customers" && <CustomersConnection />}
    </div>
  );
}

/** Shared form state: a working copy of the saved settings, sending only what actually changed. */
function useConnForm() {
  const { data, error, reload } = usePoll<Connections>(() => api.connections(), 0);
  const [vals, setVals] = useState<Record<string, unknown>>({});
  const [initial, setInitial] = useState<Record<string, unknown>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!data) return;
    const v: Record<string, unknown> = {};
    Object.entries(data.fields).forEach(([k, f]) => { v[k] = f.secret ? null : f.value; });
    setVals(v);
    setInitial(v);
  }, [data]);

  const set = (k: string, v: unknown) => setVals((old) => ({ ...old, [k]: v }));
  // typed accessors: a generic get() would narrow "file" to a literal type and break comparisons
  const str = (k: string, fallback = ""): string => { const v = vals[k]; return v === undefined || v === null ? fallback : String(v); };
  const num = (k: string, fallback: number): number => { const v = vals[k]; return v === undefined || v === null || v === "" ? fallback : Number(v); };
  const obj = <T,>(k: string, fallback: T): T => (vals[k] === undefined || vals[k] === null ? fallback : (vals[k] as T));
  const field = (k: string): ConnField | undefined => data?.fields[k];

  const changed = useMemo(() => {
    const out: Record<string, unknown> = {};
    Object.entries(vals).forEach(([k, v]) => {
      const f = data?.fields[k];
      if (!f) return;
      if (f.secret) { if (v !== null) out[k] = v; return; }
      if (JSON.stringify(v) !== JSON.stringify(initial[k])) out[k] = v;
    });
    return out;
  }, [vals, initial, data]);

  const save = async (extra: Record<string, unknown> = {}) => {
    setBusy(true); setMsg(null); setErrors({});
    try {
      const payload = { ...changed, ...extra };
      if (!Object.keys(payload).length) { setMsg("Nothing to save."); return; }
      const r = await api.saveConnections(payload);
      if (r.ok) { setMsg("Saved. The bot uses this from now on."); await reload(); }
      else { setErrors(r.errors); setMsg("Please fix the marked fields."); }
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };

  /** Values to send to a Test button: what is on screen, secrets only when retyped. */
  const draft = () => {
    const out: Record<string, unknown> = {};
    Object.entries(vals).forEach(([k, v]) => {
      const f = data?.fields[k];
      if (!f) return;
      if (f.secret) { if (v !== null && v !== "") out[k] = v; return; }
      out[k] = v;
    });
    return out;
  };

  return { data, error, reload, vals, set, str, num, obj, field, errors, msg, setMsg, busy, setBusy, save, draft, dirty: Object.keys(changed).length > 0 };
}

// ---------------- orders: which products customers are told about ----------------
const PRODUCTS: [string, string][] = [["pouch", "Pouches"], ["label_sleeve", "Labels & sleeves"]];
const kindOf = (report: string) => /pouch/i.test(report) ? "pouch" : /label|sleeve/i.test(report) ? "label_sleeve" : "";

/** Tick the kinds of product the bot may talk about. The kind comes from each report's name, so the
 *  reports in the URL box are listed under the kind they count as. */
function ProductPicker({ f }: { f: ReturnType<typeof useConnForm> }) {
  const skip = f.str("orders_skip_products", "").split(",").map((x) => x.trim()).filter(Boolean);
  const reports = f.str("orders_api_url", "").split(/\s+/).filter(Boolean)
    .map((u) => { try { return new URL(u).searchParams.get("reportId") || u.split("/").pop() || u; } catch { return u; } });
  const toggle = (k: string) => {
    const next = skip.includes(k) ? skip.filter((x) => x !== k) : [...skip, k];
    if (next.length >= PRODUCTS.length) return; // at least one stays on
    f.set("orders_skip_products", PRODUCTS.map(([key]) => key).filter((key) => next.includes(key)).join(","));
  };
  return (
    <div className="border-t border-slate-100 pt-3 space-y-2">
      <div>
        <div className="font-medium text-sm">Products shared with customers</div>
        <div className="text-xs text-slate-500">Untick a kind and its orders are not loaded at all: the bot, order auto-updates and
          workflows never tell a customer about them. At least one kind stays ticked. Takes effect at the next data load after you press <b>Save</b>.</div>
      </div>
      <div className="flex flex-wrap gap-2">
        {PRODUCTS.map(([key, label]) => {
          const on = !skip.includes(key);
          const mine = reports.filter((r) => kindOf(r) === key);
          return (
            <label key={key} className={`cursor-pointer rounded-xl border-2 px-3 py-2 text-sm min-w-[200px] ${on ? "border-emerald-600 bg-emerald-50" : "border-slate-300 bg-white text-slate-500"}`}>
              <input type="checkbox" className="mr-2 align-middle" checked={on} disabled={on && skip.length === PRODUCTS.length - 1}
                onChange={() => toggle(key)} />
              <b>{label}</b> <span className="text-xs">{on ? "shared" : "not shared"}</span>
              <div className="text-[11px] text-slate-500 mt-0.5">{mine.length ? mine.join(", ") : "no report with this name in the URLs"}</div>
            </label>
          );
        })}
      </div>
      {reports.some((r) => !kindOf(r)) && (
        <div className="text-xs text-slate-500">Always shared (the name says neither): {reports.filter((r) => !kindOf(r)).join(", ")}</div>
      )}
      {f.errors.orders_skip_products && <div className="text-xs text-rose-600">{f.errors.orders_skip_products}</div>}
    </div>
  );
}

// ---------------- orders: keep only some rows ----------------
const partsOf = (v: string) => v.split(/\s*[+,/&;|]\s*/).map((x) => x.trim().toLowerCase()).filter(Boolean);

/** "Only use rows where Panels includes Front": pick a column, tick the parts a row must have. */
function RowFilter({ f, test }: { f: ReturnType<typeof useConnForm>; test: Preview | null }) {
  const column = f.str("orders_filter_column", "");
  const ticked = f.str("orders_filter_values", "").split(",").map((x) => x.trim()).filter(Boolean);
  const mode = f.str("orders_filter_mode", "any");
  const keepBlank = f.str("orders_filter_blank", "leave_out") === "keep";
  const choices = test?.column_choices ?? {};
  const columns = Array.from(new Set([...Object.keys(choices), ...(column ? [column] : [])]));
  const found = Object.entries(choices).find(([k]) => k.trim().toLowerCase() === column.trim().toLowerCase())?.[1];
  const on = !!column && ticked.length > 0;
  const want = ticked.map((t) => t.toLowerCase());
  const keeps = (value: string) => {
    const have = new Set(partsOf(value));
    if (have.size === 0 && keepBlank) return true;
    return mode === "all" ? want.every((w) => have.has(w)) : want.some((w) => have.has(w));
  };
  const setTicked = (list: string[]) => f.set("orders_filter_values", list.join(", "));
  const toggle = (v: string) => setTicked(ticked.some((t) => t.toLowerCase() === v.toLowerCase())
    ? ticked.filter((t) => t.toLowerCase() !== v.toLowerCase()) : [...ticked, v]);
  const outcome = (found?.values ?? []).map((v) => ({ ...v, kept: on ? keeps(v.value) : true }));
  const kept = outcome.filter((o) => o.kept).reduce((n, o) => n + o.rows, 0);
  const total = outcome.reduce((n, o) => n + o.rows, 0);

  return (
    <div className="border-t border-slate-100 pt-3 space-y-2">
      <div>
        <div className="font-medium text-sm">Only use some rows</div>
        <div className="text-xs text-slate-500">Leave out rows the bot should never show a customer, e.g. keep only rows whose <b>Panels</b> include <b>Front</b>. Rows left out are not loaded at all.</div>
      </div>
      <div className="grid sm:grid-cols-2 gap-3">
        <Row label="Column" hint={columns.length ? "Columns with a few repeating values." : "Press Test connection to list the columns."}>
          <select className="input w-full" value={column} onChange={(e) => { f.set("orders_filter_column", e.target.value); setTicked([]); }}>
            <option value="">No filter - use every row</option>
            {columns.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </Row>
        {ticked.length > 1 && (
          <Row label="A row is kept when it has">
            <select className="input w-full" value={mode} onChange={(e) => f.set("orders_filter_mode", e.target.value)}>
              <option value="any">any one of the ticked values</option>
              <option value="all">all of the ticked values</option>
            </select>
          </Row>
        )}
      </div>
      {column && (
        <div className="space-y-2">
          <div className="text-xs font-medium text-slate-700">Keep rows whose {column} include{ticked.length > 1 ? (mode === "all" ? " all of" : " any of") : ""}:</div>
          {found ? (
            <div className="flex flex-wrap gap-2">
              {found.parts.filter((p) => p.value).map((p) => {
                const isOn = ticked.some((t) => t.toLowerCase() === p.value.toLowerCase());
                return (
                  <label key={p.value} className={`cursor-pointer rounded-full border px-3 py-1 text-xs ${isOn ? "border-emerald-600 bg-emerald-50 text-emerald-800 font-semibold" : "border-slate-300 text-slate-600"}`}>
                    <input type="checkbox" className="mr-1.5 align-middle" checked={isOn} onChange={() => toggle(p.value)} />
                    {p.value} <span className="opacity-60">({p.rows})</span>
                  </label>
                );
              })}
            </div>
          ) : (
            <div className="text-xs text-amber-700">Press <b>Test connection</b> to load the values in {column}.{ticked.length ? ` Ticked now: ${ticked.join(", ")}.` : ""}</div>
          )}
          {on && (
            <label className="flex items-start gap-2 text-xs cursor-pointer">
              <input type="checkbox" className="mt-0.5" checked={keepBlank}
                onChange={(e) => f.set("orders_filter_blank", e.target.checked ? "keep" : "leave_out")} />
              <span><b>Also keep rows where {column} is blank</b>, for items that have no {column} at all (e.g. labels
                and sleeves have no Panels).{found && (() => {
                  const b = found.values.filter((v) => !partsOf(v.value).length).reduce((n, v) => n + v.rows, 0);
                  return <span className="text-slate-500"> {b} row{b === 1 ? "" : "s"} {b === 1 ? "is" : "are"} blank.</span>;
                })()} {!keepBlank && <span className="text-slate-500">Unticked, they are left out.</span>}</span>
            </label>
          )}
          {found && on && (
            <div className="rounded-lg border border-slate-200 overflow-hidden">
              <div className="bg-slate-50 px-3 py-1.5 text-xs font-medium text-slate-700">{kept} of {total} rows kept, {total - kept} left out</div>
              <table className="w-full text-xs">
                <tbody>
                  {outcome.map((o) => (
                    <tr key={o.value} className="border-t border-slate-100">
                      <td className="px-3 py-1">{o.value || <i className="text-slate-400">(blank)</i>}</td>
                      <td className="px-3 py-1 text-right text-slate-500">{o.rows} rows</td>
                      <td className={`px-3 py-1 text-right font-semibold ${o.kept ? "text-emerald-700" : "text-rose-600"}`}>{o.kept ? "Shown" : "Hidden"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {column && !ticked.length && found && <div className="text-xs text-amber-700">Nothing ticked yet, so every row is still used.</div>}
        </div>
      )}
    </div>
  );
}

// ---------------- orders ----------------
function OrdersConnection() {
  const f = useConnForm();
  const [test, setTest] = useState<Preview | null>(null);
  const [running, setRunning] = useState(false);

  useEffect(() => { if (f.data?.last_orders_preview && !test) setTest(f.data.last_orders_preview); }, [f.data, test]);

  const source = f.str("orders_source", "file");
  const headers = test?.headers ?? [];
  const map = f.obj<Record<string, string>>("orders_column_map", {});
  const setMap = (k: string, v: string) => f.set("orders_column_map", { ...map, [k]: v });
  const matchBy = f.str("orders_match_by", "name");

  const runTest = async () => {
    f.setBusy(true); f.setMsg(null);
    try { setTest(await api.testOrders(f.draft())); } catch (e) { f.setMsg((e as Error).message); } finally { f.setBusy(false); }
  };
  const refreshNow = async () => {
    setRunning(true);
    try { const r = await api.refreshOrders(); f.setMsg(r.ok ? `Loaded ${r.accepted} order rows.` : `Failed: ${r.error}`); }
    catch (e) { f.setMsg((e as Error).message); } finally { setRunning(false); }
  };

  if (f.error) return <ErrorBox msg={f.error} />;
  if (!f.data) return <div className="text-slate-500">Loading…</div>;

  return (
    <div className="grid xl:grid-cols-2 gap-4">
      <div className="card space-y-3">
        <div className="font-medium">Where the order table comes from</div>
        <div className="grid sm:grid-cols-3 gap-2">
          <SourceCard active={source === "http"} title="API endpoint" note="A URL from your PPC/ERP system, with an API key" onClick={() => f.set("orders_source", "http")} />
          <SourceCard active={source === "sql"} title="Database query" note="Read straight from a MySQL / SQL Server database" onClick={() => f.set("orders_source", "sql")} />
          <SourceCard active={source === "file"} title="File on this server" note="A file that another system writes for you" onClick={() => f.set("orders_source", "file")} />
        </div>

        {source === "http" && (
          <div className="space-y-3">
            <Row label="Endpoint URL" hint="The address that returns the BOM PPC table. Several reports? One URL per line (e.g. pouches, then labels & sleeves) - their rows are joined into one table.">
              <textarea className="input w-full font-mono text-xs" rows={3} value={f.str("orders_api_url", "")} onChange={(e) => f.set("orders_api_url", e.target.value)}
                placeholder={"https://ppc.yourcompany.com/api/data?reportId=bom-pouch-open\nhttps://ppc.yourcompany.com/api/data?reportId=bom-label-sleeve-open"} spellCheck={false} />
              {f.errors.orders_api_url && <div className="text-xs text-red-600 mt-1">{f.errors.orders_api_url}</div>}
            </Row>
            <div className="grid sm:grid-cols-2 gap-3">
              <Row label="Request type"><Choice value={f.str("orders_api_method", "GET")} choices={f.field("orders_api_method")?.choices ?? []} onChange={(v) => f.set("orders_api_method", v)} /></Row>
              <Row label="Send the key as" hint="Ask your PPC team which one they expect.">
                <Choice value={f.str("orders_api_key_in", "header")} choices={f.field("orders_api_key_in")?.choices ?? []} onChange={(v) => f.set("orders_api_key_in", v)}
                  labels={{ header: "A header", query: "Part of the URL", bearer: "Bearer token" }} />
              </Row>
            </div>
            <div className="grid sm:grid-cols-2 gap-3">
              <Row label="API key" hint="Stored encrypted. Never shown again.">
                <Secret field={f.field("orders_api_key")} value={f.vals.orders_api_key as string | null} onChange={(v) => f.set("orders_api_key", v)} />
              </Row>
              {f.str("orders_api_key_in", "header") !== "bearer" && (
                <Row label="Key name" hint="e.g. X-API-Key or apikey"><Text value={f.str("orders_api_key_name", "")} onChange={(v) => f.set("orders_api_key_name", v)} mono /></Row>
              )}
            </div>
            {f.str("orders_api_method", "GET") === "POST" && (
              <Row label="Request body (optional)" hint="JSON sent with the request, if the endpoint needs it.">
                <Text value={f.str("orders_api_body", "")} onChange={(v) => f.set("orders_api_body", v)} mono />
              </Row>
            )}
          </div>
        )}

        {source === "sql" && (
          <div className="space-y-3">
            <Row label="Database connection" hint="Stored encrypted, e.g. mysql+pymysql://user:pass@host/db">
              <Secret field={f.field("orders_sql_url")} value={f.vals.orders_sql_url as string | null} onChange={(v) => f.set("orders_sql_url", v)} placeholder="mysql+pymysql://user:pass@host/db" />
            </Row>
            <Row label="Query" hint="Read-only. It should return one row per order item.">
              <textarea className="input w-full font-mono text-xs" rows={3} value={f.str("orders_sql_query", "")} onChange={(e) => f.set("orders_sql_query", e.target.value)} placeholder="SELECT * FROM bom_ppc_status" />
              {f.errors.orders_sql_query && <div className="text-xs text-rose-600 mt-0.5">{f.errors.orders_sql_query}</div>}
            </Row>
          </div>
        )}

        {source === "file" && (
          <Row label="File path on the server" hint="Any of .json, .csv, .xlsx or .html.">
            <Text value={f.str("orders_file_path", "")} onChange={(v) => f.set("orders_file_path", v)} mono placeholder="D:\\PPC\\orders.xlsx" error={f.errors.orders_file_path} />
          </Row>
        )}

        <div className="grid sm:grid-cols-2 gap-3">
          <Row label="File format" hint="Leave on automatic unless it guesses wrong.">
            <Choice value={f.str("orders_format", "auto")} choices={f.field("orders_format")?.choices ?? []} onChange={(v) => f.set("orders_format", v)}
              labels={{ auto: "Detect automatically", json: "JSON", csv: "CSV", xlsx: "Excel", html: "HTML table" }} />
          </Row>
          {(f.str("orders_format", "auto") === "xlsx" || f.str("orders_format", "auto") === "auto") && (
            <Row label="Excel sheet (optional)" hint="Leave empty for the first sheet."><Text value={f.str("orders_sheet", "")} onChange={(v) => f.set("orders_sheet", v)} /></Row>
          )}
        </div>

        <ProductPicker f={f} />

        <RowFilter f={f} test={test} />

        <div className="border-t border-slate-100 pt-3 grid sm:grid-cols-2 gap-3">
          <Row label="Check for new data every" hint="Minutes. Lower means fresher status, more calls to your PPC system.">
            <div className="flex items-center gap-2"><Num value={f.num("order_refresh_minutes", 5)} onChange={(v) => f.set("order_refresh_minutes", v)} error={f.errors.order_refresh_minutes} /><span className="text-sm text-slate-500">minutes</span></div>
          </Row>
          <Row label="Warn me if data is older than" hint="Raises an alert and shows a red badge on the Overview.">
            <div className="flex items-center gap-2"><Num value={f.num("orders_stale_minutes", 30)} onChange={(v) => f.set("orders_stale_minutes", v)} error={f.errors.orders_stale_minutes} /><span className="text-sm text-slate-500">minutes</span></div>
          </Row>
        </div>

        <div className="flex flex-wrap gap-2 items-center border-t border-slate-100 pt-3">
          <button className="btn-ghost" disabled={f.busy} onClick={runTest}>Test connection</button>
          <button className="btn-primary" disabled={f.busy || !f.dirty} onClick={() => f.save()}>Save</button>
          <button className="btn-ghost" disabled={running} onClick={refreshNow}>{running ? "Loading…" : "Load data now"}</button>
          {f.msg && <span className="text-sm text-slate-600">{f.msg}</span>}
        </div>
        <div className="text-xs text-slate-500">{f.data.env_note}</div>
      </div>

      <div className="card space-y-3">
        <div className="font-medium">Test result</div>
        {!test ? (
          <div className="text-sm text-slate-500">Press <b>Test connection</b> to see the columns your system returns, then match them below.</div>
        ) : (
          <>
            <ResultBox ok={test.ok}>
              {test.ok
                ? `Read ${test.total_raw} rows from the source, ${test.mapped} usable${test.skipped ? `, ${test.skipped} skipped` : ""}.`
                : test.error || "Could not read the data."}
              {test.source && <div className="text-xs opacity-80 mt-0.5 break-all">{test.source}</div>}
            </ResultBox>
            {test.warnings?.length > 0 && <div className="text-xs text-amber-700">{test.warnings.join(" · ")}</div>}
            {test.backup?.on && (
              <div className={`text-xs ${test.backup.writable ? "text-slate-500" : "text-rose-600"}`}>
                {test.backup.writable ? `Backups go to ${test.backup.dir}` : `Backup folder: ${test.backup.error}`}
              </div>
            )}
            {headers.length > 0 && <div className="text-xs text-slate-500">Columns found: {headers.join(" | ")}</div>}
          </>
        )}

        <div className="border-t border-slate-100 pt-3">
          <div className="font-medium text-sm mb-1">Match the columns</div>
          <p className="text-xs text-slate-500 mb-2">
            Tell the bot which column in your table means what. Every column is optional: remove what your table
            does not have, add any other column you want a workflow to read, and change a match at any time.
          </p>
          <div className="mb-2"><MatchBy value={matchBy} onChange={(v) => f.set("orders_match_by", v)} /></div>
          <ColumnMatcher headers={headers} get={(k) => map[k] ?? ""} set={setMap}
            custom={f.obj<CustomColumn[]>("orders_custom_columns", [])}
            setCustom={(next) => f.set("orders_custom_columns", next)} customError={f.errors.orders_custom_columns}
            standard={f.data.column_fields.map((k) => ({
              key: k, label: COLUMN_LABELS[k] || k,
              withoutIt: k === "so_no" ? WITHOUT_SO : k === "real_status" ? WITHOUT_STATUS
                : k === "customer_name" && matchBy === "name" ? withoutLink("name", "customer code")
                : k === "customer_code" && matchBy === "code" ? withoutLink("customer code", "name") : undefined,
            }))} />
          {f.errors.orders_column_map && <div className="text-xs text-rose-600 mt-1">{f.errors.orders_column_map}</div>}
          <div className="text-xs text-slate-500 mt-2">
            The item description is what a customer reads next to an item code, so a workflow can show
            "FG-2001 — Spice pouch 200g". Connection status stays inside the system — it is never sent to a customer.
            A column you add yourself can be shown to a customer by a workflow, so leave internal notes out.
          </div>
        </div>

        {test?.skipped ? (
          <div className="border-t border-slate-100 pt-3 overflow-auto">
            <div className="font-medium text-sm mb-1 text-amber-700">
              {test.skipped} row{test.skipped === 1 ? "" : "s"} would be skipped
            </div>
            <p className="text-xs text-slate-500 mb-2">
              A row is left out when it is empty, or has no order number, or does not say which customer it belongs
              to - the bot could never show it to anyone. Everything else is imported as normal.
            </p>
            {test.skipped_rows.length > 0 && (
              <table className="w-full">
                <thead><tr>{Object.keys(test.skipped_rows[0]).map((k) => <th key={k} className="th">{k === "row" ? "Row" : k === "reason" ? "Why" : k}</th>)}</tr></thead>
                <tbody>{test.skipped_rows.map((r, i) => (
                  <tr key={i}>{Object.entries(r).map(([k, v], j) => (
                    <td key={j} className={`td text-xs ${k === "reason" ? "text-amber-700" : ""}`}>{String(v ?? "") || "—"}</td>
                  ))}</tr>
                ))}</tbody>
              </table>
            )}
            {test.skipped > test.skipped_rows.length && (
              <div className="text-xs text-slate-500 mt-1">
                Showing the first {test.skipped_rows.length}. The import history keeps the same list for every run.
              </div>
            )}
          </div>
        ) : null}

        {test?.sample?.length ? (
          <div className="border-t border-slate-100 pt-3 overflow-auto">
            <div className="font-medium text-sm mb-1">First rows, as the bot reads them</div>
            <table className="w-full">
              <thead><tr>{Object.keys(test.sample[0]).map((k) => <th key={k} className="th">{k}</th>)}</tr></thead>
              <tbody>{test.sample.map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j} className="td font-mono text-xs">{v === null ? "—" : String(v)}</td>)}</tr>)}</tbody>
            </table>
          </div>
        ) : null}
      </div>
    </div>
  );
}

// ---------------- customers ----------------
const CRON_DAILY = /^(\d{1,2}) (\d{1,2}) \* \* \*$/;

function CustomersConnection() {
  const f = useConnForm();
  const [test, setTest] = useState<CustomerTest | null>(null);
  const [running, setRunning] = useState(false);
  const [advanced, setAdvanced] = useState(false);

  const source = f.str("customers_source", "local");
  const headers = test?.headers ?? [];
  const matchBy = f.str("orders_match_by", "name");
  const cron = f.str("customer_sync_cron", "10 6 * * *");
  const daily = CRON_DAILY.exec(cron);
  const time = daily ? `${daily[2].padStart(2, "0")}:${daily[1].padStart(2, "0")}` : "";

  const runTest = async () => {
    f.setBusy(true); f.setMsg(null);
    try { setTest(await api.testCustomers(f.draft())); } catch (e) { f.setMsg((e as Error).message); } finally { f.setBusy(false); }
  };
  const importNow = async () => {
    setRunning(true);
    try { const r = await api.importCustomers(); f.setMsg(r.ok ? `Imported ${r.accepted} customers, ${r.rejected} rejected.` : `Failed: ${r.error}`); }
    catch (e) { f.setMsg((e as Error).message); } finally { setRunning(false); }
  };

  if (f.error) return <ErrorBox msg={f.error} />;
  if (!f.data) return <div className="text-slate-500">Loading…</div>;

  return (
    <div className="grid xl:grid-cols-2 gap-4">
      <div className="card space-y-3">
        <div className="font-medium">Where the SAP customer Excel is</div>
        <div className="grid sm:grid-cols-3 gap-2">
          <SourceCard active={source === "local"} title="Folder or network share" note="A path on this server, e.g. D:\SAP\customers.xlsx" onClick={() => f.set("customers_source", "local")} />
          <SourceCard active={source === "dropbox"} title="Dropbox app" note="A folder in your Dropbox account (needs app keys)" onClick={() => f.set("customers_source", "dropbox")} />
          <SourceCard active={source === "url"} title="Share link" note="A Dropbox, Drive, OneDrive or SharePoint link — no keys needed" onClick={() => f.set("customers_source", "url")} />
        </div>

        {source === "local" && (
          <Row label="File path" hint={<>Full path on the machine running the bot. A network share works too: <span className="font-mono">\\\\server\\sap\\customers.xlsx</span></>}>
            <Text value={f.str("customers_file_path", "")} onChange={(v) => f.set("customers_file_path", v)} mono placeholder="D:\SAP\exports\customers.xlsx" error={f.errors.customers_file_path} />
          </Row>
        )}

        {source === "dropbox" && (
          <div className="space-y-3">
            <div className="text-xs text-slate-500">
              Only needed to read a <b>folder path</b> inside your Dropbox account. If all you have is a shared link to
              the file, use <b>Share link</b> instead — no keys at all. Otherwise create a scoped app at
              dropbox.com/developers with the <span className="font-mono">files.content.read</span> permission and paste
              its details here.
            </div>
            <Row label="App key"><Text value={f.str("dropbox_app_key", "")} onChange={(v) => f.set("dropbox_app_key", v)} mono error={f.errors.dropbox_app_key} /></Row>
            <div className="grid sm:grid-cols-2 gap-3">
              <Row label="App secret"><Secret field={f.field("dropbox_app_secret")} value={f.vals.dropbox_app_secret as string | null} onChange={(v) => f.set("dropbox_app_secret", v)} /></Row>
              <Row label="Refresh token"><Secret field={f.field("dropbox_refresh_token")} value={f.vals.dropbox_refresh_token as string | null} onChange={(v) => f.set("dropbox_refresh_token", v)} /></Row>
            </div>
            <Row label="File path inside Dropbox"><Text value={f.str("dropbox_file_path", "")} onChange={(v) => f.set("dropbox_file_path", v)} mono placeholder="/SAP/customers.xlsx" /></Row>
          </div>
        )}

        {source === "url" && (
          <div className="space-y-3">
            <Row label="Share link" hint={<>Paste the link exactly as the Share button gives it — Dropbox, Google Drive, OneDrive, SharePoint or any direct HTTPS link. It is turned into a download link for you (Dropbox <span className="font-mono">dl=1</span>, Drive <span className="font-mono">export=download</span>). Read-only is enough; no app key, secret or token.</>}>
              <Text value={f.str("customers_url", "")} onChange={(v) => f.set("customers_url", v)} placeholder="https://www.dropbox.com/scl/fi/…/customers.xlsx?rlkey=…&dl=0" error={f.errors.customers_url} />
            </Row>
            <div className="rounded-md border border-sky-200 bg-sky-50 px-2 py-1.5 text-[11px] text-sky-900">
              The link has to be one <b>anyone with the link can view</b>, and must point at the file itself, not at a
              folder. A link that asks for a password or a login answers with a web page, and the Test button says so.
            </div>
            <div className="grid sm:grid-cols-3 gap-3">
              <Row label="Key (optional)"><Secret field={f.field("customers_url_key")} value={f.vals.customers_url_key as string | null} onChange={(v) => f.set("customers_url_key", v)} /></Row>
              <Row label="Send it as"><Choice value={f.str("customers_url_key_in", "header")} choices={f.field("customers_url_key_in")?.choices ?? []} onChange={(v) => f.set("customers_url_key_in", v)}
                labels={{ header: "A header", query: "Part of the URL", bearer: "Bearer token" }} /></Row>
              {f.str("customers_url_key_in", "header") !== "bearer" && (
                <Row label="Key name"><Text value={f.str("customers_url_key_name", "")} onChange={(v) => f.set("customers_url_key_name", v)} mono /></Row>
              )}
            </div>
          </div>
        )}

        <Row label="Excel sheet (optional)" hint="Leave empty to use the first sheet."><Text value={f.str("customers_sheet", "")} onChange={(v) => f.set("customers_sheet", v)} /></Row>

        <div className="border-t border-slate-100 pt-3">
          <Row label="Import every day at" hint="Set this a few minutes after SAP writes the export.">
            {!advanced && daily ? (
              <div className="flex items-center gap-2">
                <input type="time" className="input" value={time} onChange={(e) => { const [h, m] = e.target.value.split(":"); f.set("customer_sync_cron", `${Number(m)} ${Number(h)} * * *`); }} />
                <button type="button" className="btn-ghost text-xs" onClick={() => setAdvanced(true)}>Advanced</button>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <Text value={cron} onChange={(v) => f.set("customer_sync_cron", v)} mono />
                <button type="button" className="btn-ghost text-xs" onClick={() => { f.set("customer_sync_cron", "10 6 * * *"); setAdvanced(false); }}>Simple</button>
              </div>
            )}
          </Row>
          {f.errors.customer_sync_cron && <div className="text-xs text-rose-600">{f.errors.customer_sync_cron}</div>}
        </div>

        <div className="flex flex-wrap gap-2 items-center border-t border-slate-100 pt-3">
          <button className="btn-ghost" disabled={f.busy} onClick={runTest}>Test connection</button>
          <button className="btn-primary" disabled={f.busy || !f.dirty} onClick={() => f.save()}>Save</button>
          <button className="btn-ghost" disabled={running} onClick={importNow}>{running ? "Importing…" : "Import now"}</button>
          {f.msg && <span className="text-sm text-slate-600">{f.msg}</span>}
        </div>
      </div>

      <div className="card space-y-3">
        <div className="font-medium">Test result</div>
        {!test ? (
          <div className="text-sm text-slate-500">Press <b>Test connection</b> to read the file and check the column names — nothing is imported.</div>
        ) : (
          <>
            <ResultBox ok={test.ok}>
              {test.ok ? `${test.accepted} customers would be imported${test.rejected ? `, ${test.rejected} skipped` : ""}.` : test.error || "Could not read the file."}
              {test.source && <div className="text-xs opacity-80 mt-0.5 break-all">{test.source}</div>}
            </ResultBox>
            {test.warnings && test.warnings.length > 0 && (
              <div className="text-xs text-amber-700">{test.warnings.join(" · ")}</div>
            )}
            {test.backup?.on && (
              <div className={`text-xs ${test.backup.writable ? "text-slate-500" : "text-rose-600"}`}>
                {test.backup.writable ? `Backups go to ${test.backup.dir}` : `Backup folder: ${test.backup.error}`}
              </div>
            )}
            {headers.length > 0 && <div className="text-xs text-slate-500">Columns found: {headers.join(" | ")}</div>}
          </>
        )}

        <div className="border-t border-slate-100 pt-3">
          <div className="font-medium text-sm mb-1">Match the columns</div>
          <p className="text-xs text-slate-500 mb-2">
            The WhatsApp number is the one column the list cannot do without - it is how the bot knows who is
            writing. Everything else is optional: remove what your export does not have, and add any other column
            you want a workflow to read.
          </p>
          <div className="mb-2"><MatchBy value={matchBy} onChange={(v) => f.set("orders_match_by", v)} /></div>
          <ColumnMatcher headers={headers} get={(k) => f.str(k, "")} set={(k, v) => f.set(k, v)}
            errors={f.errors} custom={f.obj<CustomColumn[]>("customers_custom_columns", [])}
            setCustom={(next) => f.set("customers_custom_columns", next)} customError={f.errors.customers_custom_columns}
            standard={[
              { key: "customers_col_contact", label: "WhatsApp number", locked: true },
              { key: "customers_col_name", label: "Customer name (must match the PPC table exactly)",
                withoutIt: matchBy === "name" ? withoutLink("name", "customer code") : "the bot greets customers without their name." },
              { key: "customers_col_code", label: "Customer code",
                withoutIt: matchBy === "code" ? withoutLink("customer code", "name") : undefined },
              { key: "customers_col_so", label: "SO number (one row per order — used by workflows)" },
            ]} />
        </div>

        {test?.sample?.length ? (
          <div className="border-t border-slate-100 pt-3 overflow-auto">
            <div className="font-medium text-sm mb-1">First customers, as the bot reads them</div>
            <table className="w-full">
              <thead><tr><th className="th">WhatsApp number</th><th className="th">Code</th><th className="th">Name (exact)</th><th className="th">From the file</th>
                {Object.keys(test.sample[0].extra ?? {}).map((k) => <th key={k} className="th">{k}</th>)}</tr></thead>
              <tbody>{test.sample.map((r, i) => (
                <tr key={i}><td className="td font-mono text-xs">{r.phone}</td><td className="td text-xs">{r.code || "—"}</td>
                  <td className="td font-mono text-xs">{r.name ? `"${r.name}"` : "—"}</td><td className="td font-mono text-xs">{r.raw_contact}</td>
                  {Object.values(r.extra ?? {}).map((v, j) => <td key={j} className="td text-xs">{v || "—"}</td>)}</tr>
              ))}</tbody>
            </table>
          </div>
        ) : null}

        {test?.rejected_rows?.length ? (
          <div className="border-t border-slate-100 pt-3 overflow-auto">
            <div className="font-medium text-sm mb-1 text-amber-700">
              {test.rejected} row{test.rejected === 1 ? "" : "s"} would be skipped
            </div>
            <p className="text-xs text-slate-500 mb-2">
              A customer is left out when the WhatsApp number cannot be read, when the same number appears twice, or
              when the value their orders are matched on is blank. Everyone else is imported as normal.
            </p>
            <table className="w-full">
              <thead><tr>{Object.keys(test.rejected_rows[0]).map((k) => <th key={k} className="th">{k}</th>)}</tr></thead>
              <tbody>{test.rejected_rows.map((r, i) => <tr key={i}>{Object.values(r).map((v, j) => <td key={j} className="td text-xs">{String(v ?? "")}</td>)}</tr>)}</tbody>
            </table>
          </div>
        ) : null}
      </div>
    </div>
  );
}

// ---------------- history ----------------
function History() {
  const [kind, setKind] = useState("");
  const { data, error, reload } = usePoll(() => api.imports(kind || undefined), 10000, [kind]);
  const [open, setOpen] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  const upload = async () => {
    const fl = file.current?.files?.[0];
    if (!fl) return;
    setBusy(true);
    try { const r = await api.importCustomers(fl); setOpen(r.id); reload(); }
    finally { setBusy(false); if (file.current) file.current.value = ""; }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <select className="input" value={kind} onChange={(e) => setKind(e.target.value)}>
          <option value="">All</option><option value="customers">Customers</option><option value="orders">Orders</option>
        </select>
        <div className="ml-auto flex flex-wrap items-center gap-2 min-w-0">
          <input ref={file} type="file" accept=".xlsx,.xls" className="text-sm max-w-full" aria-label="Excel file to upload" />
          <button className="btn-primary" disabled={busy} onClick={upload}>{busy ? "Importing…" : "Upload an Excel once"}</button>
        </div>
      </div>
      <ErrorBox msg={error} />
      <div className="card p-0 overflow-auto">
        {!data || data.length === 0 ? (
          <Empty>No imports yet.</Empty>
        ) : (
          <table className="w-full">
            <thead><tr><th className="th">Finished</th><th className="th">Kind</th><th className="th">Result</th><th className="th">Source</th><th className="th">Rows</th><th className="th">Accepted</th><th className="th">Rejected</th><th className="th"></th></tr></thead>
            <tbody>
              {data.map((r) => (
                <>
                  <tr key={r.id} className="hover:bg-slate-50">
                    <td className="td text-xs whitespace-nowrap">{fmt(r.finished_at)}</td>
                    <td className="td capitalize">{r.kind}</td>
                    <td className="td"><Badge tone={r.ok ? "green" : "red"}>{r.ok ? "ok" : "failed"}</Badge></td>
                    <td className="td text-xs break-all max-w-xs">{r.source}</td>
                    <td className="td">{r.total_rows}</td>
                    <td className="td">{r.accepted}</td>
                    <td className="td">{r.rejected ? <span className="text-amber-600 font-medium">{r.rejected}</span> : 0}</td>
                    <td className="td"><button className="btn-ghost" onClick={() => setOpen(open === r.id ? null : r.id)}>{open === r.id ? "Hide" : "Details"}</button></td>
                  </tr>
                  {open === r.id && (
                    <tr key={`${r.id}-d`}>
                      <td className="td bg-slate-50" colSpan={8}>
                        {r.error && <div className="text-rose-700 text-sm mb-2">Error: {r.error}</div>}
                        {r.warnings.length > 0 && <div className="text-amber-700 text-sm mb-2">Warnings: {r.warnings.join(" · ")}</div>}
                        <div className="text-xs text-slate-500 mb-2">Columns found: {r.raw_headers.join(" | ") || "—"}</div>
                        {r.rejected_rows.length > 0 ? (
                          <table className="w-full bg-white">
                            <thead><tr>{Object.keys(r.rejected_rows[0]).map((k) => <th key={k} className="th">{k}</th>)}</tr></thead>
                            <tbody>{r.rejected_rows.map((row, i) => <tr key={i}>{Object.values(row).map((v, j) => <td key={j} className="td text-xs">{String(v ?? "")}</td>)}</tr>)}</tbody>
                          </table>
                        ) : <div className="text-sm text-slate-500">No rejected rows.</div>}
                      </td>
                    </tr>
                  )}
                </>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}


/** A copy of every import, kept as a file. The bot's database only ever holds the newest import, so
 *  this is what answers "what did PPC say last Tuesday?" - and, pointed at a synced folder such as
 *  Google Drive, it carries the copy off the server by itself. */
function BackupCard() {
  const f = useConnForm();
  if (f.error) return <ErrorBox msg={f.error} />;
  if (!f.data) return null;
  const info = f.data.backup;
  const dir = f.str("backup_dir", "");
  const files = info.files ?? [];

  return (
    <div className="card space-y-3">
      <div>
        <div className="font-medium">Backup of every import</div>
        <p className="text-xs text-slate-500 mt-0.5">
          Each time the order table or the customer list is read, the data is also written to this folder exactly as
          it arrived, named by date. The bot keeps only the newest import in its database - this folder is the history.
          Leave it empty to switch backups off.
        </p>
      </div>

      <Row label="Folder" hint={<>A local folder, a network share, or a synced folder like Google Drive or OneDrive — anything this machine can write to.</>}>
        <Text value={dir} onChange={(v) => f.set("backup_dir", v)} mono
          placeholder="G:\My Drive\Pouchwale\bot-backups" error={f.errors.backup_dir} />
      </Row>
      <Row label="Keep the newest" hint="Older files of each kind are deleted after every import. 0 keeps everything.">
        <div className="flex items-center gap-2">
          <Num value={f.num("backup_keep", 60)} onChange={(v) => f.set("backup_keep", v)} error={f.errors.backup_keep} />
          <span className="text-sm text-slate-500">files of each kind</span>
        </div>
      </Row>

      {dir.trim() ? (
        <ResultBox ok={info.writable}>
          {info.writable
            ? `Writing backups to ${info.dir}`
            : info.error || "That folder cannot be written to."}
        </ResultBox>
      ) : (
        <div className="text-xs text-slate-500">Backups are off. Nothing is written anywhere.</div>
      )}

      <div className="flex flex-wrap gap-2 items-center border-t border-slate-100 pt-3">
        <button className="btn-primary" disabled={f.busy || !f.dirty} onClick={() => f.save()}>Save</button>
        <button className="btn-ghost" disabled={f.busy} onClick={() => f.reload()}>Check the folder again</button>
        {f.msg && <span className="text-sm text-slate-600">{f.msg}</span>}
      </div>

      {files.length > 0 && (
        <div className="border-t border-slate-100 pt-3 overflow-auto">
          <div className="font-medium text-sm mb-1">In that folder now</div>
          <table className="w-full">
            <thead><tr><th className="th">File</th><th className="th">Data</th><th className="th">Size</th><th className="th">Written</th></tr></thead>
            <tbody>
              {files.map((b) => (
                <tr key={b.name}>
                  <td className="td font-mono text-xs">{b.name}</td>
                  <td className="td text-xs capitalize">{b.kind === "orders" ? "Order data" : "Customer list"}</td>
                  <td className="td text-xs">{b.size < 1024 ? `${b.size} B` : `${Math.round(b.size / 1024)} KB`}</td>
                  <td className="td text-xs text-slate-500">{fmt(b.at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="text-xs text-slate-500">
        A backup never holds up an import: if the folder is unreachable the customers still get answered, the import
        still happens, and the reason appears here and in the import history.
      </div>
    </div>
  );
}
