import { useState } from "react";
import { api } from "../api";
import { Empty, ErrorBox, fmt, usePoll } from "../ui";

export default function Data() {
  const [tab, setTab] = useState<"customers" | "orders" | "outbox" | "queue">("customers");
  const [q, setQ] = useState("");
  const customers = usePoll(() => api.customers(q), 10000, [q, tab]);
  const orders = usePoll(() => api.orders(q), 10000, [q, tab]);
  const outbox = usePoll(() => api.outbox(), 5000, [tab]);
  const queue = usePoll(() => api.queue(), 5000, [tab]);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <h1 className="page-title">Browse data</h1>
        <div className="flex flex-wrap gap-1 sm:ml-2">
          {(["customers", "orders", "outbox", "queue"] as const).map((t) => (
            <button key={t} className={`btn ${tab === t ? "bg-brand-600 text-white border-brand-600" : "bg-white border-slate-300"}`} onClick={() => setTab(t)}>{t}</button>
          ))}
        </div>
        {(tab === "customers" || tab === "orders") && <input className="input ml-auto" placeholder="Search" value={q} onChange={(e) => setQ(e.target.value)} />}
      </div>
      <ErrorBox msg={customers.error || orders.error || outbox.error || queue.error} />
      <div className="card p-0 overflow-auto">
        {tab === "customers" && (!customers.data?.length ? <Empty>No customers.</Empty> : (
          <table className="w-full">
            <thead><tr><th className="th">Phone (waId)</th><th className="th">Code</th><th className="th">Name (exact)</th><th className="th">Raw contact</th>
              {Object.keys(customers.data[0].extra ?? {}).map((k) => <th key={k} className="th">{k}</th>)}
              {customers.data.some((c) => c.listed_so.length > 0) && (
                <th className="th">{customers.data[0].so_label}</th>
              )}
              <th className="th">Found in PPC</th><th className="th">Imported</th></tr></thead>
            <tbody>{customers.data.map((c) => (
              <tr key={c.phone}><td className="td font-mono">{c.phone}{c.is_test && <span className="badge bg-pw-yellow text-ink ml-1">test</span>}</td><td className="td">{c.code || "—"}</td><td className="td font-mono text-xs">{c.name ? `"${c.name}"` : "—"}</td><td className="td font-mono text-xs">{c.raw_contact}</td>
                {Object.values(c.extra ?? {}).map((v, j) => (
                  <td key={j} className="td text-xs align-top"><Values text={v} /></td>
                ))}
                {customers.data!.some((x) => x.listed_so.length > 0) && (
                  <td className="td text-xs align-top"><SoList numbers={c.listed_so} empty="—" /></td>
                )}
                <td className="td text-xs align-top"><SoList numbers={c.so_numbers} empty="none" /></td>
                <td className="td text-xs text-slate-500">{fmt(c.imported_at)}</td></tr>
            ))}</tbody>
          </table>
        ))}
        {tab === "orders" && (!orders.data?.length ? <Empty>No orders cached.</Empty> : (
          <table className="w-full">
            <thead><tr><th className="th">SO</th><th className="th">PO</th><th className="th">FG item</th><th className="th">Description</th><th className="th">Customer name (exact)</th><th className="th">Customer code</th><th className="th">Real status (sent)</th><th className="th">Connection status (internal)</th>
              {Object.keys(orders.data[0].extra ?? {}).map((k) => <th key={k} className="th">{k}</th>)}
              <th className="th">Fetched</th></tr></thead>
            <tbody>{orders.data.map((o) => (
              <tr key={o.id}><td className="td font-mono">{o.so_no || "—"}{o.is_test && <span className="badge bg-pw-yellow text-ink ml-1">test</span>}</td><td className="td font-mono text-xs">{o.po_no}</td><td className="td font-mono text-xs">{o.fg_item_code}</td><td className="td text-xs">{o.fg_description}</td>
                <td className="td font-mono text-xs">{o.customer_name ? `"${o.customer_name}"` : "—"}</td><td className="td font-mono text-xs">{o.customer_code}</td>
                <td className="td">{o.real_status}</td><td className="td text-xs text-slate-400">{o.connection_status}</td>
                {Object.values(o.extra ?? {}).map((v, j) => <td key={j} className="td text-xs">{v || "—"}</td>)}
                <td className="td text-xs text-slate-500">{fmt(o.fetched_at)}</td></tr>
            ))}</tbody>
          </table>
        ))}
        {tab === "outbox" && (!outbox.data?.length ? <Empty>Nothing sent yet (in-memory, resets on restart).</Empty> : (
          <table className="w-full">
            <thead><tr><th className="th">At</th><th className="th">Phone</th><th className="th">Kind</th><th className="th">Text</th></tr></thead>
            <tbody>{[...outbox.data].reverse().map((o, i) => (
              <tr key={i}><td className="td text-xs whitespace-nowrap">{fmt(o.at)}</td><td className="td font-mono text-xs">{o.phone}</td><td className="td text-xs">{o.kind}{o.options ? ` [${o.options.items.map((x) => x.title).join(" / ")}]` : ""}{o.sent ? " · sent" : " · mock"}</td><td className="td whitespace-pre-wrap text-sm">{o.text}</td></tr>
            ))}</tbody>
          </table>
        ))}
        {tab === "queue" && (!queue.data?.length ? <Empty>Queue is empty.</Empty> : (
          <table className="w-full">
            <thead><tr><th className="th">Id</th><th className="th">Phone</th><th className="th">Status</th><th className="th">Attempts</th><th className="th">Error</th><th className="th">Updated</th></tr></thead>
            <tbody>{queue.data.map((r) => (
              <tr key={r.id}><td className="td">{r.id}</td><td className="td font-mono text-xs">{r.phone}</td><td className="td text-xs">{r.status}</td><td className="td">{r.attempts}</td><td className="td text-xs text-rose-700">{r.error}</td><td className="td text-xs text-slate-500">{fmt(r.updated_at)}</td></tr>
            ))}</tbody>
          </table>
        ))}
      </div>
    </div>
  );
}

/** Every order number a customer has, in full. Long lists wrap rather than being cut: "and 12 more"
 *  is exactly the thing somebody is looking at this page to see. */
function SoList({ numbers, empty }: { numbers: string[]; empty: string }) {
  if (!numbers || numbers.length === 0) return <span className="text-slate-400">{empty}</span>;
  return (
    <div className="max-w-md">
      <div className="text-[10px] text-slate-400">{numbers.length} order{numbers.length === 1 ? "" : "s"}</div>
      <div className="flex flex-wrap gap-1 mt-0.5">
        {numbers.map((so) => (
          <span key={so} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px]">{so}</span>
        ))}
      </div>
    </div>
  );
}

/** One of the owner's own columns. When their export has a row per order the value is a list, so it
 *  wraps and is shown in full - a list cut off in the middle answers nothing. */
function Values({ text }: { text: string }) {
  const parts = (text || "").split(", ").filter(Boolean);
  if (parts.length === 0) return <span className="text-slate-400">—</span>;
  if (parts.length === 1) return <span className="break-words">{parts[0]}</span>;
  return <SoList numbers={parts} empty="—" />;
}
