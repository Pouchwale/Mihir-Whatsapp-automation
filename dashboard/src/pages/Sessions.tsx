import { useState } from "react";
import { Link } from "react-router-dom";
import { api, type HandoverInfo, type TeamMember } from "../api";
import { AssignBox, ChatPanel, Who } from "../conversation";
import { Badge, Empty, ErrorBox, STEP_TONE, ago, fmt, usePoll, Ago, Elapsed, Until } from "../ui";

export default function Sessions() {
  const { data, error, reload } = usePoll(() => api.sessions(), 5000);
  const [sel, setSel] = useState<string | null>(null);
  const people = usePoll(() => api.handovers(), 5000);
  const team = usePoll(() => api.team(), 30000);
  // Whose chat is whose: the one place the page reads it from, so the table, the chat window and
  // the "with a person" card can never disagree.
  const heldBy = (phone: string): HandoverInfo | null => (people.data ?? []).find((p) => p.phone === phone) ?? null;
  const [assign, setAssign] = useState<string | null>(null);  // the number whose Assign box is open
  const [notice, setNotice] = useState("");

  const refresh = async () => { await people.reload(); await reload(); };

  return (
    <div className="space-y-4">
      <h1 className="page-title">Live sessions</h1>
      <ErrorBox msg={error} />
      {notice && (
        <div className="rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 flex items-start gap-2">
          <span className="flex-1">{notice}</span>
          <button className="text-amber-700 hover:underline" onClick={() => setNotice("")}>Dismiss</button>
        </div>
      )}
      <WithAPerson people={people.data ?? []} onChange={refresh} onAssign={setAssign} />
      <WorkflowRuns />
      <div className="card p-0 overflow-auto">
        {!data || data.length === 0 ? (
          <Empty>No sessions yet.</Empty>
        ) : (
          <table className="w-full">
            <thead><tr><th className="th">Phone</th><th className="th">Customer</th><th className="th">Who is answering</th><th className="th">Step</th><th className="th">SO / FG</th><th className="th">Lang</th><th className="th">Updated</th><th className="th"></th></tr></thead>
            <tbody>
              {data.map((s) => {
                const held = heldBy(s.phone);
                return (
                <tr key={s.phone} onClick={() => setSel(s.phone)} className="cursor-pointer hover:bg-slate-50"
                  title={`Open the chat with ${s.phone}`}>
                  <td className="td font-mono">{s.phone}</td>
                  <td className="td">{s.customer_name || <span className="text-rose-600">unknown</span>}</td>
                  <td className="td text-xs">
                    {held ? <Who info={held} /> : <span className="text-slate-500">the bot</span>}
                  </td>
                  <td className="td"><Badge tone={STEP_TONE[s.step]}>{s.step}</Badge>{s.pending_value && <span className="text-xs text-slate-500 ml-1">? {s.pending_value}</span>}</td>
                  <td className="td font-mono text-xs">{s.so_no || "—"}{s.fg_code ? ` / ${s.fg_code}` : ""}{s.attempts ? <span className="text-amber-600 ml-1">({s.attempts} tries)</span> : null}</td>
                  <td className="td">{s.language}</td>
                  <td className="td text-xs text-slate-500" title={fmt(s.updated_at)}><Ago at={s.updated_at} /></td>
                  <td className="td text-right text-xs text-brand-700">Open chat</td>
                </tr>
              );})}
            </tbody>
          </table>
        )}
      </div>

      <TeamCard team={team.data ?? []} reload={team.reload} />

      {sel && (
        <ChatPanel phone={sel} held={heldBy(sel)} onClose={() => setSel(null)}
          onAssign={() => setAssign(sel)} onChanged={refresh} />
      )}
      {assign && (
        <AssignBox phone={assign} current={heldBy(assign)} team={team.data ?? []}
          onClose={() => setAssign(null)}
          onDone={async (warning) => { setNotice(warning); await refresh(); await team.reload(); }} />
      )}
    </div>
  );
}

/** Customers a live workflow is talking to right now; the order-status bot's own sessions are below. */
function WorkflowRuns() {
  const { data, reload } = usePoll(() => api.workflowRuns(), 5000);
  if (!data || data.length === 0) return null;
  const end = async (phone: string) => {
    if (!confirm(`Let ${phone} out of the workflow? Their next message is answered as if they had just written in.`)) return;
    await api.workflowEndRun(phone);
    await reload();
  };
  return (
    <div className="card p-0 overflow-auto">
      <div className="px-4 pt-3 pb-1 font-medium text-sm">Inside a workflow now</div>
      <table className="w-full">
        <thead>
          <tr><th className="th">Phone</th><th className="th">Workflow</th><th className="th">At the step</th><th className="th">Started by</th><th className="th">Time inside</th><th className="th">Updated</th><th className="th"></th></tr>
        </thead>
        <tbody>
          {data.map((r) => (
            <tr key={r.phone}>
              <td className="td font-mono">{r.phone}</td>
              <td className="td">
                <Link className="text-brand-700 hover:underline" to={`/workflows/${r.workflow}`}>{r.title}</Link>
                <span className="text-xs text-slate-400 ml-1">v{r.version}</span>
              </td>
              <td className="td">{r.step || "—"}{r.status === "waiting" && <span className="text-xs text-amber-700 ml-1">(in a Wait step, next <Until at={r.due_at} />)</span>}</td>
              <td className="td text-xs text-slate-600">{r.trigger || "—"}</td>
              <td className="td text-sm font-bold tabular-nums"><Elapsed from={r.started_at} /></td>
              <td className="td text-xs text-slate-500"><Ago at={r.updated_at} /></td>
              <td className="td text-right"><button className="btn-ghost text-xs" onClick={() => end(r.phone)}>End</button></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Chats a person has taken: the bot says nothing to these numbers until they are handed back. */
function WithAPerson({ people, onChange, onAssign }: {
  people: HandoverInfo[];
  onChange: () => Promise<void>;
  onAssign: (phone: string) => void;
}) {
  if (people.length === 0) return null;
  return (
    <div className="card p-0 overflow-auto">
      <div className="px-4 pt-3 pb-1">
        <div className="font-medium text-sm">With a person — the bot is quiet</div>
        <div className="text-xs text-slate-500">
          WATI does not tell the bot when an agent solves a chat, so hand it back here when you are done - or it comes
          back by itself after the silence set in Settings.
        </div>
      </div>
      <table className="w-full">
        <thead>
          <tr><th className="th">Phone</th><th className="th">Customer</th><th className="th">With</th><th className="th">Given to them</th><th className="th">Waiting since</th><th className="th">Bot back by itself</th><th className="th"></th></tr>
        </thead>
        <tbody>
          {people.map((p) => (
            <tr key={p.phone}>
              <td className="td font-mono">{p.phone}</td>
              <td className="td">{p.customer_name || <span className="text-slate-400">—</span>}</td>
              <td className="td text-xs">
                {p.assignee ? <Who info={p} /> : <span className="text-amber-700">nobody in particular</span>}
                <div className="text-slate-400">{p.source}</div>
              </td>
              <td className="td text-xs text-slate-500" title={p.assigned_at ? fmt(p.assigned_at) : ""}>
                {<Ago at={p.assigned_at} empty={"—"} />}
              </td>
              <td className="td text-xs text-slate-500" title={fmt(p.started_at)}><Ago at={p.started_at} /></td>
              <td className="td text-xs text-slate-500">{p.returns_at ? fmt(p.returns_at) : "only by hand"}</td>
              <td className="td text-right whitespace-nowrap">
                <button className="btn-ghost text-xs" onClick={() => onAssign(p.phone)}>
                  {p.assignee ? "Give to someone else" : "Choose who"}
                </button>
                <button className="btn-ghost text-xs" onClick={async () => { await api.handBack(p.phone); await onChange(); }}>
                  Hand back to bot
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Your team: who chats can be given to. WATI has no way to list its own operators or teams, so
 *  this list is kept here - and it is the list a team dashboard will read later. */
function TeamCard({ team, reload }: { team: TeamMember[]; reload: () => Promise<unknown> }) {
  const [open, setOpen] = useState(false);
  const [edit, setEdit] = useState<TeamMember | "new" | null>(null);

  const remove = async (m: TeamMember) => {
    if (!confirm(`Take ${m.name} off the list? Chats they are handling keep their name.`)) return;
    await api.deleteTeamMember(m.id);
    await reload();
  };

  return (
    <div className="card p-0 overflow-hidden">
      <button className="w-full flex items-center gap-2 px-4 py-3 text-left hover:bg-slate-50"
        onClick={() => setOpen(!open)} aria-expanded={open}>
        <span className="font-medium text-sm">Your team</span>
        <span className="text-xs text-slate-500">
          {team.length === 0 ? "nobody yet - add whoever answers chats" : `${team.length} on the list`}
        </span>
        <span className="ml-auto text-xs text-brand-700">{open ? "Hide" : "Manage"}</span>
      </button>
      {open && (
        <div className="border-t border-slate-200">
          {team.length > 0 && (
            <table className="w-full">
              <thead>
                <tr><th className="th">Name</th><th className="th">In WATI</th><th className="th">Note</th><th className="th">Chats now</th><th className="th"></th></tr>
              </thead>
              <tbody>
                {team.map((m) => (
                  <tr key={m.id} className={m.active ? "" : "opacity-60"}>
                    <td className="td text-sm">
                      {m.name}{!m.active && <span className="ml-1 text-[10px] text-slate-400">(switched off)</span>}
                    </td>
                    <td className="td text-xs font-mono">
                      {m.wati_kind === "team" ? `team: ${m.wati_target}`
                        : m.wati_target || <span className="font-sans text-slate-400">not in WATI</span>}
                    </td>
                    <td className="td text-xs text-slate-500">{m.note || "—"}</td>
                    <td className="td text-xs">{m.chats}</td>
                    <td className="td text-right whitespace-nowrap">
                      <button className="btn-ghost text-xs" onClick={() => setEdit(m)}>Edit</button>
                      <button className="btn-ghost text-xs" onClick={() => void remove(m)}>Remove</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="p-3">
            {edit ? (
              <MemberForm member={edit === "new" ? null : edit} onClose={() => setEdit(null)}
                onSaved={async () => { setEdit(null); await reload(); }} />
            ) : (
              <button className="btn-ghost text-xs" onClick={() => setEdit("new")}>+ Add someone</button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function MemberForm({ member, onClose, onSaved }: {
  member: TeamMember | null;
  onClose: () => void;
  onSaved: () => Promise<void>;
}) {
  const [name, setName] = useState(member?.name ?? "");
  const [kind, setKind] = useState(member ? member.wati_kind : "operator");
  const [target, setTarget] = useState(member?.wati_target ?? "");
  const [note, setNote] = useState(member?.note ?? "");
  const [active, setActive] = useState(member?.active ?? true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const save = async () => {
    setBusy(true);
    setErr(null);
    try {
      await api.saveTeamMember(member?.id ?? null, {
        name,
        wati_email: kind === "operator" ? target : "",
        wati_team: kind === "team" ? target : "",
        note,
        active,
      });
      await onSaved();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-md border border-slate-200 p-3 space-y-2">
      <div className="grid gap-2 md:grid-cols-2">
        <label className="block space-y-1">
          <span className="text-xs font-medium text-slate-600">Name</span>
          <input className="input w-full" value={name} placeholder="Ramesh Patel, or Dispatch team"
            onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="block space-y-1">
          <span className="text-xs font-medium text-slate-600">In WATI, the chat goes to</span>
          <select className="input w-full" value={kind} onChange={(e) => { setKind(e.target.value); setTarget(""); }}>
            <option value="operator">This person (their WATI login)</option>
            <option value="team">A WATI team</option>
            <option value="">Nobody - just record it here</option>
          </select>
        </label>
        {kind !== "" && (
          <label className="block space-y-1 md:col-span-2">
            <span className="text-xs font-medium text-slate-600">
              {kind === "operator" ? "Their WATI email address" : "Team name, exactly as in WATI"}
            </span>
            <input className="input w-full font-mono" value={target}
              placeholder={kind === "operator" ? "ramesh@yourcompany.com" : "Dispatch"}
              onChange={(e) => setTarget(e.target.value)} />
          </label>
        )}
        <label className="block space-y-1 md:col-span-2">
          <span className="text-xs font-medium text-slate-600">Note (optional)</span>
          <input className="input w-full" value={note} placeholder="Sales, mornings"
            onChange={(e) => setNote(e.target.value)} />
        </label>
      </div>
      <label className="flex items-center gap-2 text-xs text-slate-600">
        <input type="checkbox" checked={active} onChange={(e) => setActive(e.target.checked)} />
        On duty - offer them when a chat is assigned
      </label>
      <div className="text-[11px] text-slate-500">
        WATI identifies a person by the email they sign in with and a team by its name, and gives no way to list
        either - so these are typed and spelling matters. Assigning is a WATI Pro/Business feature; on a lower plan
        the chat stays in WATI&apos;s Unassigned queue, and the name here still says who is dealing with it.
      </div>
      {err && <div className="rounded-md border border-rose-200 bg-rose-50 px-2 py-1.5 text-[11px] text-rose-800">{err}</div>}
      <div className="flex items-center gap-2">
        <button className="btn-primary" disabled={busy || !name.trim()} onClick={() => void save()}>
          {busy ? "Saving…" : "Save"}
        </button>
        <button className="btn-ghost" disabled={busy} onClick={onClose}>Cancel</button>
      </div>
    </div>
  );
}
