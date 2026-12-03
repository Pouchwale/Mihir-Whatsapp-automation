import { Fragment, useState } from "react";
import { Download, ShieldAlert, ShieldCheck } from "lucide-react";
import { system, type ActivityFilters } from "../api";
import { Empty, ErrorBox, fmt, usePoll } from "../ui";

const PAGE = 100;

/** Every action anyone (or anything) took: who, when, from where, what changed. Read-only. */
export default function Activity() {
  const [f, setF] = useState<ActivityFilters>({ limit: PAGE, offset: 0 });
  const [draft, setDraft] = useState<ActivityFilters>({});
  const [open, setOpen] = useState<number | null>(null);
  const data = usePoll(() => system.activity(f), 15000, [JSON.stringify(f)]);
  const chain = usePoll(() => system.verifyActivity(), 60000);
  const [err, setErr] = useState<string | null>(null);

  const apply = () => setF({ ...draft, limit: PAGE, offset: 0 });
  const exp = async (kind: "json" | "csv") => {
    setErr(null);
    try { await system.exportActivity(f, kind); } catch (e) { setErr((e as Error).message); }
  };
  const total = data.data?.total ?? 0;
  const set = (k: keyof ActivityFilters) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setDraft({ ...draft, [k]: e.target.value });

  return (
    <>
      <div className="flex flex-wrap items-end gap-3 justify-between">
        <div>
          <h1 className="page-title">Activity log</h1>
          <p className="page-sub">Who did what, when, from which address, and what changed. Nothing here can be edited or deleted from the site.</p>
        </div>
        <div className="flex items-center gap-2">
          {chain.data && (chain.data.ok
            ? <span className="badge !py-1 bg-emerald-50 text-emerald-800 border-2 border-ink"><ShieldCheck className="w-3.5 h-3.5" /> {chain.data.checked} entries untampered</span>
            : <span className="badge !py-1 bg-orange-100 text-orange-800 border-2 border-ink"><ShieldAlert className="w-3.5 h-3.5" /> Changed outside the app at entry #{chain.data.broken_at}</span>)}
          <button className="btn-ghost" onClick={() => exp("json")}><Download className="w-4 h-4" /> JSON</button>
          <button className="btn-ghost" onClick={() => exp("csv")}><Download className="w-4 h-4" /> CSV</button>
        </div>
      </div>

      <div className="card flex flex-wrap items-end gap-3">
        <div className="flex-1 min-w-[180px]"><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Search</div>
          <input className="input w-full" placeholder="action, phone, setting, IP…" value={draft.q || ""} onChange={set("q")} onKeyDown={(e) => e.key === "Enter" && apply()} /></div>
        <div><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Kind</div>
          <select className="input" value={draft.category || ""} onChange={set("category")}>
            <option value="">all</option>{(data.data?.categories || []).map((c) => <option key={c} value={c}>{c}</option>)}
          </select></div>
        <div><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Who</div>
          <input className="input w-36" value={draft.actor || ""} onChange={set("actor")} /></div>
        <div><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">Result</div>
          <select className="input" value={draft.ok || ""} onChange={set("ok")}>
            <option value="">all</option><option value="true">worked</option><option value="false">failed / refused</option>
          </select></div>
        <div><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">From</div><input type="date" className="input" value={draft.date_from || ""} onChange={set("date_from")} /></div>
        <div><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] mb-1">To</div><input type="date" className="input" value={draft.date_to || ""} onChange={set("date_to")} /></div>
        <button className="btn-primary" onClick={apply}>Filter</button>
        <button className="btn-ghost" onClick={() => { setDraft({}); setF({ limit: PAGE, offset: 0 }); }}>Clear</button>
      </div>
      <ErrorBox msg={err || data.error} />

      <div className="card !p-0 overflow-x-auto">
        <table className="w-full">
          <thead><tr><th className="th">When</th><th className="th">Who</th><th className="th">Kind</th><th className="th">Action</th><th className="th">On</th><th className="th">From</th><th className="th">Result</th></tr></thead>
          <tbody>
            {(data.data?.items || []).map((a) => (
              <Fragment key={a.id}>
                <tr className="cursor-pointer hover:bg-slate-50" onClick={() => setOpen(open === a.id ? null : a.id)}>
                  <td className="td whitespace-nowrap">{fmt(a.at)}</td>
                  <td className="td"><div className="font-bold">{a.actor}</div>{a.role && <div className="text-xs text-slate-600">{a.role}</div>}</td>
                  <td className="td"><span className="badge bg-slate-100 text-ink">{a.category}</span></td>
                  <td className="td font-mono text-xs">{a.action}</td>
                  <td className="td text-xs max-w-[220px] truncate" title={a.target || ""}>{a.target || "-"}</td>
                  <td className="td text-xs font-mono">{a.ip || "-"}</td>
                  <td className="td">{a.ok ? <span className="badge bg-emerald-100 text-emerald-800">ok</span> : <span className="badge bg-orange-100 text-orange-800">failed</span>}</td>
                </tr>
                {open === a.id && (
                  <tr><td className="td bg-slate-50" colSpan={7}>
                    <pre className="text-xs whitespace-pre-wrap break-all font-mono">{JSON.stringify(a.detail, null, 2)}</pre>
                    <div className="text-[11px] text-slate-600 mt-2">Browser: {a.user_agent || "-"} | entry #{a.id} | hash {a.hash.slice(0, 16)}…</div>
                  </td></tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {!data.loading && !data.data?.items.length && <Empty>Nothing matches.</Empty>}
      </div>
      <div className="flex items-center justify-between text-sm font-bold">
        <span>{total} entr{total === 1 ? "y" : "ies"}</span>
        <div className="flex gap-2">
          <button className="btn-ghost" disabled={!f.offset} onClick={() => setF({ ...f, offset: Math.max(0, (f.offset || 0) - PAGE) })}>Newer</button>
          <button className="btn-ghost" disabled={(f.offset || 0) + PAGE >= total} onClick={() => setF({ ...f, offset: (f.offset || 0) + PAGE })}>Older</button>
        </div>
      </div>
    </>
  );
}
