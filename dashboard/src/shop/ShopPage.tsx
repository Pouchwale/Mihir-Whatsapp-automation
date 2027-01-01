import { useState } from "react";
import { Badge, Empty, ErrorBox, Stat, fmt, usePoll } from "../ui";
import { shop, type ShopState } from "./api";

const PAGE = 50;
const STATES: [ShopState, string, string][] = [
  ["queued", "Waiting", "amber"], ["sending", "Sending", "amber"], ["sent", "Sent", "blue"], ["delivered", "Delivered", "green"],
  ["read", "Read", "green"], ["failed", "Failed", "red"], ["skipped", "Not sent: not a test number", "slate"],
];
const stateOf = (s: string) => STATES.find(([k]) => k === s) ?? [s, s, "slate"];

/** The Pouchwale Mini shop's own page: its connection, its templates and its messages. Nothing of the bot's own is changed here. */
export default function ShopPage() {
  const [state, setState] = useState("");
  const [phone, setPhone] = useState("");
  const [page, setPage] = useState(1);
  const top = usePoll(() => shop.overview(), 30000);
  const list = usePoll(() => shop.messages({ state, phone, page, page_size: PAGE }), 10000, [state, phone, page]);
  const o = top.data, week = o?.week ?? {}, total = list.data?.total ?? 0;
  const n = (...k: ShopState[]) => k.reduce((sum, s) => sum + (week[s] ?? 0), 0);

  return (
    <div className="space-y-4">
      <div>
        <h1 className="page-title">Pouchwale Mini shop</h1>
        <p className="page-sub">Order updates the online shop sends through this bot. Which updates go out is chosen in the shop's Admin, under Customer updates.</p>
      </div>
      <ErrorBox msg={top.error || list.error} />
      {o && (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(170px,1fr))] gap-3">
            <Stat label="Shop connection" value={o.connected ? "On" : "Off"} tone={o.connected ? undefined : "red"}
              sub={o.connected ? "the key is set" : "SHOP_API_KEY is not set on the server"} />
            <Stat label="Messages go to" value={o.audience === "everyone" ? "Everyone" : "Test numbers"}
              sub={o.audience === "everyone" ? "all shop customers" : "set SHOP_AUDIENCE to everyone to open it"} />
            <Stat label="Sent, last 7 days" value={n("sent", "delivered", "read")} sub={`${n("delivered", "read")} delivered, ${n("read")} read`} />
            <Stat label="Waiting" value={n("queued", "sending")} />
            <Stat label="Failed, last 7 days" value={n("failed")} tone={n("failed") ? "red" : undefined} />
          </div>

          <div className="card !p-0 overflow-x-auto">
            <div className="px-4 pt-4 pb-2 font-extrabold">Templates in WATI</div>
            {o.templates_error ? <div className="px-4 pb-4"><ErrorBox msg={o.templates_error} /></div>
              : !o.templates.length ? <Empty>{`No template in WATI has a name starting with ${o.prefix}`}</Empty> : (
                <table className="w-full">
                  <thead><tr><th className="th">Name</th><th className="th">Language</th><th className="th">Category</th><th className="th">Status</th></tr></thead>
                  <tbody>{o.templates.map((t) => (
                    <tr key={`${t.name}/${t.language}`}>
                      <td className="td font-mono text-xs">{t.name}</td><td className="td">{t.language || "-"}</td><td className="td">{t.category || "-"}</td>
                      <td className="td"><Badge tone={t.status === "APPROVED" ? "green" : t.status === "REJECTED" ? "red" : "amber"}>{t.status.toLowerCase() || "unknown"}</Badge></td>
                    </tr>))}</tbody>
                </table>)}
          </div>
        </>
      )}

      <div className="card flex flex-wrap items-end gap-3">
        <label className="flex-1 min-w-[180px]"><span className="block text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Phone</span>
          <input className="input w-full" inputMode="tel" maxLength={20} value={phone} onChange={(e) => { setPhone(e.target.value); setPage(1); }} /></label>
        <label><span className="block text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Status</span>
          <select className="input" value={state} onChange={(e) => { setState(e.target.value); setPage(1); }}>
            <option value="">all</option>{STATES.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
          </select></label>
      </div>
      <div className="card !p-0 overflow-x-auto">
        <table className="w-full">
          <thead><tr><th className="th">When</th><th className="th">Phone</th><th className="th">Template</th><th className="th">Status</th><th className="th">Note</th></tr></thead>
          <tbody>{(list.data?.items ?? []).map((m) => {
            const [, label, tone] = stateOf(m.state);
            return (
              <tr key={m.id}>
                <td className="td whitespace-nowrap">{fmt(m.created_at)}</td><td className="td font-mono text-xs">{m.phone}</td>
                <td className="td font-mono text-xs">{m.template}</td><td className="td"><Badge tone={tone}>{label}</Badge></td>
                <td className="td text-xs">{m.error || "-"}</td>
              </tr>);
          })}</tbody>
        </table>
        {!list.loading && !total && <Empty>{state || phone ? "Nothing matches." : "The shop has not sent anything yet."}</Empty>}
      </div>
      {total > PAGE && (
        <div className="flex items-center justify-between text-sm font-bold">
          <span>{total} messages</span>
          <div className="flex gap-2">
            <button className="btn-ghost" disabled={page === 1} onClick={() => setPage(page - 1)}>Newer</button>
            <button className="btn-ghost" disabled={page * PAGE >= total} onClick={() => setPage(page + 1)}>Older</button>
          </div>
        </div>)}
    </div>
  );
}
