import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { api, SessionDetail, type HandoverInfo, type TeamMember } from "./api";
import MenuPreview from "./MenuPreview";
import { Badge, Empty, OUTCOME_TONE, STEP_TONE, ago, fmt, usePoll, Ago } from "./ui";

const FACT_LABELS: Record<string, string> = {
  step: "Step", so_no: "SO number", fg_code: "Item code", po_no: "PO number", pending: "Waiting for",
  attempts: "Tries", language: "Language", lang_chosen: "Language picked", updated_at: "Last update",
};

/* The conversation window and the people around it. Shared on purpose: Live sessions and Overview
   must open the SAME chat, with the same hand-over buttons - two copies would drift, and an agent
   would find that "Give to someone else" works on one page and not the other. */

/** Who has one chat, in one line: the name, and where it went in WATI. */
export function Who({ info }: { info: HandoverInfo }) {
  const where = info.wati_kind === "operator" ? info.wati_target
    : info.wati_kind === "team" ? `${info.wati_target} (team in WATI)` : "";
  return (
    <span title={where ? `Assigned in WATI to ${where}` : "Not assigned in WATI - only recorded here"}>
      <Badge tone="amber">{info.assignee || "a person"}</Badge>
      {where && <span className="ml-1 text-slate-400">{where}</span>}
    </span>
  );
}

/** One customer's conversation, opened the way an agent reads a chat rather than as a preview pane:
 *  the messages fill the room, and where the bot has got to sits beside them. While a person has
 *  the chat their name is in the header and the reply box is open. */
export function ChatPanel({ phone, held, onClose, onAssign, onChanged }: {
  phone: string;
  held: HandoverInfo | null;
  onClose: () => void;
  onAssign: () => void;
  onChanged: () => Promise<void>;
}) {
  const withPerson = held !== null;
  const detail = usePoll<SessionDetail | null>(() => api.session(phone), 5000, [phone]);
  const [busy, setBusy] = useState(false);
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [sendErr, setSendErr] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  // Newest message in view, as a chat should open - not scrolled to a conversation's beginning.
  useEffect(() => {
    const box = bottom.current?.parentElement;  // only the message list, never the page behind
    if (box) box.scrollTop = box.scrollHeight;
  }, [detail.data?.messages.length]);

  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      await detail.reload();
      await onChanged();
    } finally {
      setBusy(false);
    }
  };

  const send = async () => {
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true);
    setSendErr(null);
    try {
      await api.sessionReply(phone, text);
      setDraft("");
      await detail.reload();
    } catch (e) {
      setSendErr((e as Error).message);
    } finally {
      setSending(false);
    }
  };

  const session = detail.data?.session ?? null;
  const facts = Object.entries(session ?? {})
    .filter(([k, v]) => !["phone", "customer_name"].includes(k) && v !== null && v !== "");
  // Plain names and India-time dates rather than raw database fields and UTC timestamps.
  const factLabel = (k: string) => FACT_LABELS[k] ?? k.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
  const factValue = (k: string, v: unknown) =>
    typeof v === "boolean" ? (v ? "yes" : "no")
      : k.endsWith("_at") && typeof v === "string" ? `${fmt(v)} (${ago(v)})`
      : String(v);

  return (
    <div className="fixed inset-0 z-50 bg-black/40 flex items-center justify-center p-4 md:p-8" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={`Chat with ${phone}`}
        className="bg-white rounded-xl shadow-lg w-full max-w-5xl h-[86vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 px-4 py-2.5">
          <div className="min-w-0">
            <div className="font-medium truncate">
              {detail.data?.customer?.name || <span className="text-rose-600">not in your customer list</span>}
            </div>
            <div className="font-mono text-xs text-slate-500">{phone}</div>
          </div>
          {session && <Badge tone={STEP_TONE[session.step]}>{session.step}</Badge>}
          {held && (
            <span className="text-xs text-slate-600">
              with <b>{held.assignee || "a person"}</b>
              {held.assigned_at && <span className="text-slate-400"> · since <Ago at={held.assigned_at} /></span>}
              {held.wati_target && <span className="text-slate-400"> · {held.wati_target} in WATI</span>}
              {held.source && <span className="text-slate-400"> · handed over by {held.source}</span>}
            </span>
          )}
          <div className="ml-auto flex items-center gap-2">
            {withPerson ? (
              <>
                <button className="btn-ghost" disabled={busy} title="Give this chat to somebody else on your team"
                  onClick={onAssign}>
                  Give to someone else
                </button>
                <button className="btn-ghost" disabled={busy} onClick={() => act(() => api.handBack(phone))}>
                  Hand back to bot
                </button>
              </>
            ) : (
              <button className="btn-ghost" disabled={busy} title="Choose who takes this chat; the bot then stays quiet for this number"
                onClick={onAssign}>
                Hand to a person
              </button>
            )}
            <button className="btn-ghost" disabled={busy} title="Forget where they are; their next message starts a new conversation"
              onClick={() => act(() => api.resetSession(phone))}>
              Reset
            </button>
            <button className="btn-ghost !h-8 !w-8 !px-0" onClick={onClose} aria-label="Close the chat">
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 min-h-0 flex">
          <div className="flex-1 min-w-0 overflow-auto bg-[#efeae2] px-4 py-3 space-y-2">
            {!detail.data ? (
              <div className="text-sm text-slate-500">Loading…</div>
            ) : detail.data.messages.length === 0 ? (
              <Empty>No messages with this number yet.</Empty>
            ) : (
              detail.data.messages.map((m) => (
                <div key={m.id} className={`max-w-[75%] rounded-lg px-3 py-2 text-sm shadow-sm ${
                  m.direction === "in" ? "bg-white" : "bg-[#d9fdd3] ml-auto"}`}>
                  <div className="whitespace-pre-wrap break-words">{m.text}</div>
                  {m.transcript && <div className="mt-1 text-xs text-slate-500">🎤 {m.transcript}</div>}
                  {m.options && <MenuPreview options={m.options} compact />}
                  <div className="mt-1 flex items-center gap-2 text-[10px] text-slate-400">
                    {fmt(m.created_at)}
                    {m.outcome && <Badge tone={OUTCOME_TONE[m.outcome]}>{m.outcome}</Badge>}
                  </div>
                </div>
              ))
            )}
            <div ref={bottom} />
          </div>

          <aside className="hidden md:block w-64 shrink-0 overflow-auto border-l border-slate-200 p-3 space-y-2">
            <div className="text-xs font-medium text-slate-600">Where they are</div>
            {facts.length === 0 ? (
              <div className="text-xs text-slate-500">
                No conversation open — their next message starts a new one.
              </div>
            ) : (
              <div className="space-y-1.5">
                {facts.map(([k, v]) => (
                  <div key={k} className="rounded bg-slate-50 p-1.5 text-xs">
                    <div className="text-slate-400">{factLabel(k)}</div>
                    <div className="font-mono break-all">{factValue(k, v)}</div>
                  </div>
                ))}
              </div>
            )}
          </aside>
        </div>

        {sendErr && (
          <div className="border-t border-rose-200 bg-rose-50 px-4 py-1.5 text-[11px] text-rose-800">{sendErr}</div>
        )}
        {withPerson ? (
          <div className="border-t border-slate-200 p-3 space-y-1">
            <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); void send(); }}>
              <textarea className="input flex-1 resize-none" rows={2} value={draft} disabled={sending}
                placeholder="Write your reply…" aria-label="Reply to this customer"
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(); } }} />
              <button className="btn-primary" disabled={sending || !draft.trim()}>{sending ? "Sending…" : "Send"}</button>
            </form>
            <div className="text-[10px] text-slate-400">
              Goes to the customer on WhatsApp from your business number. Enter sends, Shift+Enter starts a new line.
              WhatsApp only allows a plain reply within 24 hours of their last message.
            </div>
          </div>
        ) : (
          <div className="border-t border-slate-200 px-4 py-2 text-[11px] text-slate-500">
            The bot is answering this chat, so there is nothing to type: it would talk over you. Click
            <b> Hand to a person</b> above to quieten it and reply from here. This refreshes every 5 seconds.
          </div>
        )}
      </div>
    </div>
  );
}

/** Choosing who takes a chat. The list is your team; anyone with a WATI login or team name is also
 *  given the chat inside WATI, so it reaches their own inbox and WATI notifies them. */
export function AssignBox({ phone, current, team, onClose, onDone }: {
  phone: string;
  current: HandoverInfo | null;
  team: TeamMember[];
  onClose: () => void;
  onDone: (warning: string) => Promise<void>;
}) {
  // Somebody switched off stays visible while they still hold this chat - otherwise the box would
  // show the chat as belonging to nobody.
  const choices = team.filter((m) => m.active || m.id === current?.assignee_id);
  const [pick, setPick] = useState<number | "other">(current?.assignee_id ?? (choices[0]?.id ?? "other"));
  const [typed, setTyped] = useState(current && !current.assignee_id ? current.assignee : "");
  const [alsoWati, setAlsoWati] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const chosen = typeof pick === "number" ? choices.find((m) => m.id === pick) ?? null : null;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      const r = await api.handToPerson(phone, {
        member_id: typeof pick === "number" ? pick : null,
        assignee: typeof pick === "number" ? "" : typed.trim(),
        notify_wati: alsoWati,
      });
      await onDone(r.wati_error
        ? `${phone} is now with ${r.assignee} here, but WATI would not assign it: ${r.wati_error}`
        : "");
      onClose();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-[60] bg-black/40 flex items-center justify-center p-4" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={`Give the chat with ${phone} to someone`}
        className="bg-white rounded-xl shadow-lg w-full max-w-md max-h-[86vh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 border-b border-slate-200 px-4 py-2.5">
          <div className="font-medium text-sm">{current ? "Give this chat to someone else" : "Who takes this chat?"}</div>
          <div className="font-mono text-xs text-slate-500">{phone}</div>
          <button className="btn-ghost !h-8 !w-8 !px-0 ml-auto" onClick={onClose} aria-label="Close"><X className="w-4 h-4" /></button>
        </div>

        <div className="flex-1 overflow-auto p-4 space-y-2">
          {choices.length === 0 && (
            <div className="text-xs text-slate-500">
              Nobody on your team list yet. Add whoever answers chats under <b>Your team</b> at the bottom of this
              page, or type a name below just for this chat.
            </div>
          )}
          {choices.map((m) => (
            <label key={m.id} className={`flex items-start gap-2 rounded-md border p-2 cursor-pointer ${
              pick === m.id ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`}>
              <input type="radio" name="assignee" className="mt-0.5" checked={pick === m.id}
                onChange={() => setPick(m.id)} />
              <span className="min-w-0">
                <span className="text-sm">{m.name}</span>
                {!m.active && <span className="ml-1 text-[10px] text-slate-400">(switched off)</span>}
                <span className="block text-[11px] text-slate-500">
                  {m.wati_kind === "operator" ? `WATI: ${m.wati_target}`
                    : m.wati_kind === "team" ? `WATI team: ${m.wati_target}`
                    : "no WATI login - recorded here only"}
                  {m.note ? ` · ${m.note}` : ""}
                  {m.chats > 0 ? ` · ${m.chats} chat${m.chats === 1 ? "" : "s"} open` : ""}
                </span>
              </span>
            </label>
          ))}
          <label className={`flex items-start gap-2 rounded-md border p-2 cursor-pointer ${
            pick === "other" ? "border-brand-500 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`}>
            <input type="radio" name="assignee" className="mt-0.5" checked={pick === "other"}
              onChange={() => setPick("other")} />
            <span className="min-w-0 flex-1">
              <span className="text-sm">Somebody else</span>
              <input className="input w-full mt-1" placeholder="Their name, for the record"
                aria-label="Name of whoever is taking this chat" value={typed} disabled={pick !== "other"}
                onChange={(e) => setTyped(e.target.value)} />
            </span>
          </label>

          {chosen && chosen.wati_kind && (
            <label className="flex items-center gap-2 text-xs text-slate-600">
              <input type="checkbox" checked={alsoWati} onChange={(e) => setAlsoWati(e.target.checked)} />
              Also give the chat to them in WATI ({chosen.wati_target}), so it reaches their inbox
            </label>
          )}
          <div className="text-[11px] text-slate-500">
            The bot goes quiet for this number either way, and your team can reply from this page or from WATI.
            {current ? " Passing a chat on does not restart how long the customer has been waiting." : ""}
          </div>
          {err && <div className="rounded-md border border-rose-200 bg-rose-50 px-2 py-1.5 text-[11px] text-rose-800">{err}</div>}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-200 px-4 py-2.5">
          <button className="btn-ghost" onClick={onClose} disabled={busy}>Cancel</button>
          <button className="btn-primary" onClick={() => void save()}
            disabled={busy || (pick === "other" && !typed.trim())}>
            {busy ? "Assigning…" : chosen ? `Give it to ${chosen.name}` : "Assign"}
          </button>
        </div>
      </div>
    </div>
  );
}
