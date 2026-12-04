import { FormEvent, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Pencil, Plus, Trash2, X } from "lucide-react";
import { testData, type TestOrder, type TestOrderIn } from "../api";
import { Label } from "../auth";
import { Empty, ErrorBox, fmt, usePoll } from "../ui";

const STATUS_IDEAS = ["Order received", "In printing", "In lamination", "Ready for dispatch", "Dispatched"];
const EMPTY_ORDER: TestOrderIn = { phone: "", so_no: "", po_no: "", fg_item_code: "", fg_description: "", real_status: "" };

/** Customers and orders typed in by hand, so the bot can be tried with your own number. They sit next
 *  to the real rows: the order refresh and the customer import keep them. */
export default function TestData() {
  const list = usePoll(() => testData.list(), 0);
  const [err, setErr] = useState<string | null>(null);
  const [cust, setCust] = useState({ phone: "", name: "", code: "" });
  const [order, setOrder] = useState<TestOrderIn>(EMPTY_ORDER);
  const [editing, setEditing] = useState<{ id: number; values: TestOrderIn } | null>(null);
  const [busy, setBusy] = useState(false);

  const customers = list.data?.customers ?? [];
  const orders = list.data?.orders ?? [];
  const byCode = list.data?.match_by === "code";

  const run = async (fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(true); setErr(null);
    try { await fn(); after?.(); list.reload(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const addCustomer = (e: FormEvent) => {
    e.preventDefault();
    run(() => testData.addCustomer(cust), () => {
      setOrder((o) => ({ ...o, phone: o.phone || cust.phone.replace(/\D/g, "").replace(/^(\d{10})$/, "91$1") }));
      setCust({ phone: "", name: "", code: "" });
    });
  };
  const addOrder = (e: FormEvent) => {
    e.preventDefault();
    run(() => testData.addOrder(order), () => setOrder({ ...EMPTY_ORDER, phone: order.phone }));
  };
  const toInput = (o: TestOrder): TestOrderIn => ({ phone: o.phone, so_no: o.so_no, po_no: o.po_no, fg_item_code: o.fg_item_code,
    fg_description: o.fg_description, real_status: o.real_status });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="page-title">Test data</h1>
          <p className="page-sub">Add a customer with your own WhatsApp number and give them orders, then message the bot to see
            what a customer would get. Test rows stay when the order table refreshes or the customer list is imported. If a
            real customer arrives with the same number, the real one takes its place.</p>
        </div>
        {(customers.length > 0 || orders.length > 0) && (
          <button className="btn-ghost" disabled={busy} onClick={() => {
            if (confirm(`Remove all test data (${customers.length} customer(s), ${orders.length} order line(s))? Real data is not touched.`))
              run(() => testData.removeAll());
          }}><Trash2 className="w-4 h-4" /> Remove all test data</button>
        )}
      </div>
      <ErrorBox msg={err || list.error} />
      {list.data && (
        <p className="text-xs font-semibold text-slate-600">
          Real data right now: {list.data.real.customers} customer(s), {list.data.real.orders} order line(s) - see <Link className="underline" to="/data">Browse data</Link>,
          where test rows carry a yellow <span className="badge bg-pw-yellow text-ink">test</span> mark.
        </p>
      )}

      <div className="grid xl:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] gap-4 items-start">
        {/* ---------------- customers ---------------- */}
        <div className="card space-y-3">
          <div className="font-display font-black uppercase text-lg leading-none">1. Test customers</div>
          <form onSubmit={addCustomer} className="space-y-2">
            <div><Label>WhatsApp number</Label>
              <input className="input w-full" placeholder="e.g. 98765 43210" value={cust.phone} onChange={(e) => setCust({ ...cust, phone: e.target.value })} /></div>
            <div className="grid grid-cols-2 gap-2">
              <div><Label>Customer name</Label>
                <input className="input w-full" placeholder="e.g. Test Pouches" value={cust.name} onChange={(e) => setCust({ ...cust, name: e.target.value })} /></div>
              <div><Label>Customer code{byCode ? "" : " (optional)"}</Label>
                <input className="input w-full" placeholder="e.g. T-001" value={cust.code} onChange={(e) => setCust({ ...cust, code: e.target.value })} /></div>
            </div>
            <button className="btn-primary" disabled={busy || !cust.phone.trim() || !cust.name.trim()}><Plus className="w-4 h-4" /> Add customer</button>
          </form>
          {customers.length === 0 ? <Empty>No test customers yet.</Empty> : (
            <table className="w-full">
              <thead><tr><th className="th">Number</th><th className="th">Name</th><th className="th">Code</th><th className="th"></th></tr></thead>
              <tbody>
                {customers.map((c) => (
                  <tr key={c.phone}>
                    <td className="td font-mono text-sm">{c.phone}</td>
                    <td className="td text-sm font-bold">{c.name}</td>
                    <td className="td font-mono text-xs">{c.code || "-"}</td>
                    <td className="td text-right">
                      <button className="btn-ghost !px-3" title="Remove this customer and their test orders" disabled={busy} onClick={() => {
                        if (confirm(`Remove ${c.name} and their test orders?`)) run(() => testData.removeCustomer(c.phone));
                      }}><Trash2 className="w-4 h-4" /></button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        {/* ---------------- orders ---------------- */}
        <div className="card space-y-3">
          <div className="font-display font-black uppercase text-lg leading-none">2. Test orders</div>
          {customers.length === 0 ? <p className="text-sm font-semibold text-slate-600">Add a test customer first.</p> : (
            <form onSubmit={addOrder} className="space-y-2">
              <OrderFields value={order} onChange={setOrder} customers={customers} />
              <button className="btn-primary" disabled={busy || !order.phone || !order.so_no.trim() || !order.real_status.trim()}>
                <Plus className="w-4 h-4" /> Add order line</button>
              <p className="text-xs font-semibold text-slate-600">One line per item. Two lines with the same SO number make the bot ask which item they mean.</p>
            </form>
          )}
          {orders.length === 0 ? <Empty>No test orders yet.</Empty> : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead><tr><th className="th">SO</th><th className="th">Customer</th><th className="th">Item</th><th className="th">Status the customer sees</th><th className="th">Changed</th><th className="th"></th></tr></thead>
                <tbody>
                  {orders.map((o) => editing?.id === o.id ? (
                    <tr key={o.id}><td className="td" colSpan={6}>
                      <div className="space-y-2">
                        <OrderFields value={editing.values} onChange={(values) => setEditing({ id: o.id, values })} customers={customers} />
                        <div className="flex gap-2">
                          <button className="btn-primary" disabled={busy} onClick={() => run(() => testData.editOrder(o.id, editing.values), () => setEditing(null))}><Check className="w-4 h-4" /> Save</button>
                          <button className="btn-ghost" onClick={() => setEditing(null)}><X className="w-4 h-4" /> Cancel</button>
                        </div>
                      </div>
                    </td></tr>
                  ) : (
                    <tr key={o.id}>
                      <td className="td font-mono text-sm">{o.so_no}{o.po_no && <div className="text-[11px] text-slate-500">PO {o.po_no}</div>}</td>
                      <td className="td text-sm">{o.customer_name}{!o.phone && <div className="text-[11px] font-bold text-rose-700">no test customer</div>}</td>
                      <td className="td text-xs"><span className="font-mono">{o.fg_item_code || "-"}</span>{o.fg_description && <div className="text-slate-600">{o.fg_description}</div>}</td>
                      <td className="td text-sm font-bold">{o.real_status}</td>
                      <td className="td text-xs text-slate-500 whitespace-nowrap">{fmt(o.added_at)}</td>
                      <td className="td whitespace-nowrap text-right">
                        <button className="btn-ghost !px-3" title="Change (e.g. move the status on)" onClick={() => setEditing({ id: o.id, values: toInput(o) })}><Pencil className="w-4 h-4" /></button>
                        <button className="btn-ghost !px-3" title="Remove" disabled={busy} onClick={() => run(() => testData.removeOrder(o.id))}><Trash2 className="w-4 h-4" /></button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function OrderFields({ value, onChange, customers }: {
  value: TestOrderIn; onChange: (v: TestOrderIn) => void; customers: { phone: string; name: string }[];
}) {
  const f = (k: keyof TestOrderIn) => ({ value: value[k], onChange: (e: React.ChangeEvent<HTMLInputElement>) => onChange({ ...value, [k]: e.target.value }) });
  return (
    <>
      <div><Label>Customer</Label>
        <select className="input w-full" value={value.phone} onChange={(e) => onChange({ ...value, phone: e.target.value })}>
          <option value="">Choose a test customer…</option>
          {customers.map((c) => <option key={c.phone} value={c.phone}>{c.name} ({c.phone})</option>)}
        </select></div>
      <div className="grid grid-cols-2 gap-2">
        <div><Label>SO number</Label><input className="input w-full" placeholder="e.g. 99001" {...f("so_no")} /></div>
        <div><Label>PO number (optional)</Label><input className="input w-full" {...f("po_no")} /></div>
        <div><Label>Item code (optional)</Label><input className="input w-full" placeholder="e.g. FG-001" {...f("fg_item_code")} /></div>
        <div><Label>Item description (optional)</Label><input className="input w-full" placeholder="e.g. 500g stand-up pouch" {...f("fg_description")} /></div>
      </div>
      <div><Label>Status the customer sees</Label>
        <input className="input w-full" placeholder="e.g. In printing" {...f("real_status")} />
        <div className="flex flex-wrap gap-1 mt-1">
          {STATUS_IDEAS.map((s) => (
            <button type="button" key={s} className="badge bg-slate-100 text-ink hover:bg-pw-yellow" onClick={() => onChange({ ...value, real_status: s })}>{s}</button>
          ))}
        </div>
      </div>
    </>
  );
}
