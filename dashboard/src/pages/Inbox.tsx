import { FormEvent, useEffect, useRef, useState } from "react";
import { ArrowRightLeft, Bot, Hand, Inbox as InboxIcon, Send } from "lucide-react";
import { inbox, type InboxDetail } from "../api";
import { Empty, ErrorBox, ago, fmt, usePoll } from "../ui";

/** The Employee inbox: chats handed to a person, answered from here (sent through WhatsApp/WATI). */
export default function Inbox() {
  const list = usePoll(() => inbox.list(), 5000);
  const [open, setOpen] = useState<string | null>(null);
  const chats = list.data?.chats || [];
  const me = list.data?.me;

  useEffect(() => {
    if (!open && chats.length) setOpen(chats[0].phone);
    if (open && list.data && !chats.some((c) => c.phone === open)) setOpen(chats[0]?.phone || null);
  }, [chats.map((c) => c.phone).join(","), open]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
      <div>
        <h1 className="page-title">Employee inbox</h1>
        <p className="page-sub">Chats a workflow handed to a person. The bot stays quiet while one of you has the chat - hand it back when you are done.</p>
      </div>
      {list.data?.bot_mode === "offline" && (
        <div className="rounded-xl border-2 border-ink bg-pw-yellow px-4 py-2 text-sm font-bold">The bot is OFFLINE: it answers nobody but test numbers. Your own replies here still go out.</div>
      )}
      <ErrorBox msg={list.error} />
      <div className="grid grid-cols-1 lg:grid-cols-[320px_1fr] gap-5 min-h-[560px]">
        <div className="card !p-0 overflow-hidden">
          <div className="th flex items-center justify-between">
            <span>{chats.length} chat{chats.length === 1 ? "" : "s"}</span>
            {me && <span className="normal-case tracking-normal font-bold">{me.name}</span>}
          </div>
          {!chats.length && <Empty><InboxIcon className="w-6 h-6 mx-auto mb-2" />Nothing waiting for you.</Empty>}
          <ul>
            {chats.map((c) => (
              <li key={c.phone}>
                <button onClick={() => setOpen(c.phone)}
                  className={`w-full text-left px-4 py-3 border-b border-slate-200 ${open === c.phone ? "bg-pw-yellow" : "hover:bg-slate-50"}`}>
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-extrabold truncate">{c.customer_name || c.phone}</span>
                    <span className="text-[11px] font-bold text-slate-600 shrink-0">{ago(c.last_message_at || c.started_at)}</span>
                  </div>
                  <div className="text-xs font-semibold text-slate-600 mt-0.5 flex items-center gap-2">
                    <span>{c.phone}</span>
                    {c.mine ? <span className="badge bg-pink-100 text-pink-800">yours</span>
                      : c.assignee_id ? <span className="badge bg-slate-100 text-ink">{c.assignee}</span>
                        : <span className="badge bg-pw-yellow text-ink">waiting</span>}
                    {!c.window_open && <span className="badge bg-orange-100 text-orange-800">24h passed</span>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </div>
        {open ? <Chat key={open} phone={open} onGone={() => { setOpen(null); list.reload(); }} onChanged={list.reload} />
          : <div className="card"><Empty>Choose a chat on the left.</Empty></div>}
      </div>
    </>
  );
}

function Chat({ phone, onGone, onChanged }: { phone: string; onGone: () => void; onChanged: () => void }) {
  const d = usePoll<InboxDetail | null>(() => inbox.chat(phone), 4000, [phone]);
  const team = usePoll(() => inbox.team(), 0);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [passTo, setPassTo] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [d.data?.messages.length]);

  const act = async (fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(true); setErr(null);
    try { await fn(); after ? after() : (d.reload(), onChanged()); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const send = (e: FormEvent) => { e.preventDefault(); if (text.trim()) act(() => inbox.reply(phone, text.trim()), () => { setText(""); d.reload(); onChanged(); }); };

  if (d.error && !d.data) return <div className="card"><ErrorBox msg={d.error} /></div>;
  const c = d.data;
  return (
    <div className="card !p-0 flex flex-col overflow-hidden">
      <div className="px-5 py-3 border-b-2 border-ink flex flex-wrap items-center gap-3 bg-white">
        <div className="min-w-0 flex-1">
          <div className="font-display font-black uppercase text-xl leading-none truncate">{c?.customer?.name || phone}</div>
          <div className="text-xs font-semibold text-slate-600 mt-1">{phone}{c?.customer?.code ? ` | ${c.customer.code}` : ""} | handed over {ago(c?.started_at)} by {c?.source || "-"}</div>
        </div>
        <button className="btn-ghost" disabled={busy} onClick={() => act(() => inbox.take(phone))}><Hand className="w-4 h-4" /> Take</button>
        <div className="flex items-center gap-1.5">
          <select className="input !h-9 !py-0" value={passTo} onChange={(e) => setPassTo(e.target.value)} aria-label="Pass to">
            <option value="">Pass to…</option>
            {(team.data || []).filter((m) => m.id !== c?.assignee_id).map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}
          </select>
          <button className="btn-ghost" disabled={busy || !passTo} onClick={() => act(() => inbox.pass(phone, Number(passTo)), () => { setPassTo(""); onChanged(); d.reload(); })}>
            <ArrowRightLeft className="w-4 h-4" /> Pass</button>
        </div>
        <button className="btn-primary" disabled={busy} onClick={() => act(() => inbox.release(phone), onGone)}><Bot className="w-4 h-4" /> Back to bot</button>
      </div>
      <div className="flex-1 overflow-y-auto px-5 py-4 space-y-2 bg-[#efeae2] min-h-[360px] max-h-[60vh]">
        {(c?.messages || []).map((m) => (
          <div key={m.id} className={`flex ${m.direction === "out" ? "justify-end" : "justify-start"}`}>
            <div className={`max-w-[75%] rounded-xl border-2 border-ink px-3 py-2 text-sm shadow-sm whitespace-pre-wrap ${
              m.direction === "out" ? (m.outcome === "agent" ? "bg-pw-yellow" : "bg-[#d9fdd3]") : "bg-white"}`}>
              {m.text || <i className="text-slate-500">({m.type})</i>}
              <div className="text-[10px] font-bold text-slate-600 mt-1 text-right">
                {m.direction === "out" ? (m.outcome === "agent" ? "your team" : "bot") : "customer"} | {fmt(m.at)}</div>
            </div>
          </div>
        ))}
        <div ref={end} />
      </div>
      <form onSubmit={send} className="border-t-2 border-ink p-3 flex gap-2 bg-white">
        {c && !c.window_open ? (
          <div className="flex-1 text-sm font-bold text-orange-800">The customer last wrote over 24 hours ago - WhatsApp only allows an approved template now. Ask an admin to send one.</div>
        ) : (
          <>
            <textarea className="input flex-1 min-h-[44px] max-h-40" rows={2} placeholder="Type your reply…" value={text}
              onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) send(e); }} />
            <button className="btn-primary self-end" disabled={busy || !text.trim()}><Send className="w-4 h-4" /> Send</button>
          </>
        )}
      </form>
      {err && <div className="px-3 pb-3"><ErrorBox msg={err} /></div>}
    </div>
  );
}
