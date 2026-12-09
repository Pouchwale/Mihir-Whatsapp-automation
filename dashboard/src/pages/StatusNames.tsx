import { useEffect, useMemo, useState } from "react";
import { Save } from "lucide-react";
import { statusNames, type StatusSeen, type StatusWording } from "../api";
import { Empty, ErrorBox, usePoll } from "../ui";

const LANGS: { key: "en" | "hi" | "gu"; label: string }[] = [
  { key: "en", label: "English" },
  { key: "hi", label: "हिंदी" },
  { key: "gu", label: "ગુજરાતી" },
];

/** What a customer reads for each production status. PPC sends values like
 *  "QUEUED|2026-11-24T05:02:34Z|…"; the dates are dropped and the owner words each status here. */
export default function StatusNames() {
  const { data, error, reload } = usePoll(() => statusNames.get(), 0);
  const [names, setNames] = useState<Record<string, StatusWording>>({});
  const [extra, setExtra] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [q, setQ] = useState("");

  useEffect(() => { if (data) setNames(data.names); }, [data]);

  // every status in the order table now, plus wording saved for statuses not in it at the moment
  const rows: StatusSeen[] = useMemo(() => {
    const seen = data?.seen ?? [];
    const known = new Set(seen.map((s) => s.key));
    const saved = Object.keys(names).filter((k) => !known.has(k))
      .map((k) => ({ key: k, lines: 0, example: "", default: k }));
    const all = [...seen, ...saved];
    const f = q.trim().toLowerCase();
    return f ? all.filter((r) => r.key.toLowerCase().includes(f) || Object.values(names[r.key] ?? {}).some((t) => t?.toLowerCase().includes(f))) : all;
  }, [data, names, q]);

  const dirty = JSON.stringify(names) !== JSON.stringify(data?.names ?? {});
  const set = (key: string, lang: "en" | "hi" | "gu", text: string) =>
    setNames((n) => ({ ...n, [key]: { ...(n[key] ?? {}), [lang]: text } }));

  const save = async () => {
    setBusy(true); setErr(null); setMsg(null);
    try {
      const r = await statusNames.save(names);
      setNames(r.names);
      setMsg("Saved. Customers see the new wording from their next message.");
      reload();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  const addKey = () => {
    const k = extra.trim();
    if (!k) return;
    setNames((n) => ({ ...n, [k]: n[k] ?? {} }));
    setExtra("");
  };

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="page-title">Status wording</h1>
          <p className="text-sm text-slate-500 max-w-3xl">
            What a customer reads as their order status, in the bot's reply and in order auto-updates.
            PPC's dates are left out (<span className="font-mono">QUEUED|2026-11-24…</span> is the status <span className="font-mono">QUEUED</span>).
            Wording for <span className="font-mono">DONE</span> covers every <span className="font-mono">DONE|…</span> that has none of its own.
            A status left empty shows as the grey text.
          </p>
        </div>
        <button className="btn-primary shrink-0" disabled={busy || !dirty} onClick={save}><Save className="w-4 h-4" /> Save</button>
      </div>
      <ErrorBox msg={error || err} />
      {msg && <div className="text-sm text-emerald-700">{msg}</div>}
      <div className="flex gap-2 items-center">
        <input className="input w-64" placeholder="Search statuses" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="text-xs text-slate-400 ml-auto">Status not in the table yet?</span>
        <input className="input w-48 font-mono" placeholder="e.g. DISPATCHED" value={extra} onChange={(e) => setExtra(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && addKey()} />
        <button className="btn-ghost" onClick={addKey}>Add</button>
      </div>
      <div className="card p-0 overflow-auto">
        {!data ? <Empty>Loading…</Empty> : rows.length === 0 ? <Empty>No statuses in the order table yet. Refresh the orders first.</Empty> : (
          <table className="w-full">
            <thead><tr>
              <th className="th">Status from PPC</th>
              {LANGS.map((l) => <th key={l.key} className="th">{l.label}</th>)}
            </tr></thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.key}>
                  <td className="td align-top">
                    <div className="font-mono text-sm">{r.key}</div>
                    <div className="text-xs text-slate-400">{r.lines ? `${r.lines} order line${r.lines === 1 ? "" : "s"}` : "not in the table now"}</div>
                  </td>
                  {LANGS.map((l) => (
                    <td key={l.key} className="td align-top">
                      <input className="input w-full" value={names[r.key]?.[l.key] ?? ""}
                        placeholder={l.key === "en" ? r.default : names[r.key]?.en || r.default}
                        onChange={(e) => set(r.key, l.key, e.target.value)} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
