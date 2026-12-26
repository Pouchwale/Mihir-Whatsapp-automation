import { FormEvent, useState } from "react";
import { Lock, Plus, Trash2, Unlock, UserCog } from "lucide-react";
import { people, type Role, type UserIn, type UserInfo } from "../api";
import { Label } from "../auth";
import { Badge, ErrorBox, ago, usePoll, Ago } from "../ui";

const ROLE_NOTE: Record<Role, string> = {
  owner: "Everything, including owners and admins. Signs in with phone + password + code.",
  admin: "Everything except managing owners and admins. Phone + password + code.",
  agent: "Old employee account. Employees now reply in WATI, so it can no longer sign in here.",
};

/** Who may sign in, and as what. */
export default function People({ me }: { me: UserInfo }) {
  const list = usePoll(() => people.list(), 0);
  const [editing, setEditing] = useState<UserInfo | "new" | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); list.reload(); } catch (e) { setErr((e as Error).message); }
  };
  return (
    <>
      <div className="flex items-end justify-between gap-3">
        <div>
          <h1 className="page-title">People</h1>
          <p className="page-sub">Owners and admins who can sign in here. Adding an admin, and removing anyone, asks for your password and a one-time code.</p>
          <p className="text-sm font-semibold text-slate-600 mt-1">Employees do not sign in here - they reply to customers in the WATI dashboard. To let workflows hand chats to them, add them under <b>Live sessions → Your team</b>.</p>
        </div>
        {me.role === "owner" && <button className="btn-primary" onClick={() => setEditing("new")}><Plus className="w-4 h-4" /> Add a person</button>}
      </div>
      <ErrorBox msg={err || list.error} />
      <div className="card !p-0 overflow-x-auto">
        <table className="w-full">
          <thead><tr><th className="th">Name</th><th className="th">Role</th><th className="th">Signs in with</th><th className="th">Email</th><th className="th">Last sign-in</th><th className="th">State</th><th className="th"></th></tr></thead>
          <tbody>
            {(list.data || []).map((u) => (
              <tr key={u.id}>
                <td className="td font-bold">{u.name}{u.id === me.id && <span className="text-xs text-slate-600"> (you)</span>}</td>
                <td className="td"><Badge tone={u.role === "agent" ? "slate" : u.role === "owner" ? "violet" : "amber"}>{u.role === "agent" ? "old employee" : u.role}</Badge></td>
                <td className="td text-sm">{u.role === "agent" ? <span className="font-mono">{u.username}</span> : <>{u.phone} <span className="text-xs text-slate-600">or {u.username}</span></>}</td>
                <td className="td text-sm">{u.email || "-"}</td>
                <td className="td text-sm"><Ago at={u.last_login_at} /></td>
                <td className="td">
                  {!u.active || u.role === "agent" ? <Badge tone="slate">switched off</Badge> : u.locked ? <Badge tone="red">locked</Badge> : <Badge tone="green">active</Badge>}
                  {u.must_change_password && <div className="text-[11px] text-slate-600 mt-1">must set own password</div>}
                </td>
                <td className="td whitespace-nowrap text-right space-x-1">
                  {u.locked && <button className="btn-ghost !px-3" title="Unlock" onClick={() => act(() => people.edit(u.id!, { unlock: true }))}><Unlock className="w-4 h-4" /></button>}
                  {u.role !== "agent" && <button className="btn-ghost !px-3" title="Edit" onClick={() => setEditing(u)}><UserCog className="w-4 h-4" /></button>}
                  {u.id !== me.id && u.role !== "owner" && (
                    <button className="btn-ghost !px-3" title="Remove access" onClick={() => {
                      if (confirm(`Remove ${u.name}'s access? They are signed out at once.`)) act(() => people.remove(u.id!));
                    }}><Trash2 className="w-4 h-4" /></button>)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing && <PersonForm me={me} person={editing === "new" ? null : editing} onClose={() => setEditing(null)} onSaved={() => { setEditing(null); list.reload(); }} />}
    </>
  );
}

function PersonForm({ me, person, onClose, onSaved }: { me: UserInfo; person: UserInfo | null; onClose: () => void; onSaved: () => void }) {
  const [v, setV] = useState<UserIn & { active: boolean }>({
    role: person?.role || "admin", name: person?.name || "", username: person?.username || "", phone: person?.phone || "",
    email: person?.email || "", password: "", active: person?.active ?? true,
  });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const roles: Role[] = me.role === "owner" ? ["admin", "owner"] : [];
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr(null);
    try {
      if (person) await people.edit(person.id!, { name: v.name, phone: v.phone, email: v.email, role: v.role, active: v.active, ...(v.password ? { password: v.password } : {}) });
      else await people.create(v);
      onSaved();
    } catch (e2) { setErr((e2 as Error).message); } finally { setBusy(false); }
  };
  const f = (k: keyof UserIn) => ({ value: String(v[k] ?? ""), onChange: (e: React.ChangeEvent<HTMLInputElement>) => setV({ ...v, [k]: e.target.value }) });
  const admin = v.role !== "agent";
  return (
    <div className="fixed inset-0 z-40 bg-ink/50 grid place-items-center p-4">
      <form onSubmit={submit} className="card w-full max-w-lg !p-7 space-y-4 !shadow-xl">
        <div className="font-display font-black uppercase text-2xl leading-none">{person ? `Edit ${person.name}` : "Add a person"}</div>
        <div>
          <Label>Role</Label>
          <div className="flex gap-2">
            {roles.map((r) => (
              <button type="button" key={r} onClick={() => setV({ ...v, role: r })}
                className={`btn ${v.role === r ? "bg-pw-pink text-white" : "bg-white text-ink"}`}>{r}</button>
            ))}
          </div>
          <p className="text-xs font-semibold text-slate-600 mt-1.5">{ROLE_NOTE[v.role]}</p>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div><Label>Name</Label><input className="input w-full" {...f("name")} /></div>
          <div><Label>User ID</Label><input className="input w-full" disabled={!!person} placeholder="e.g. riya" {...f("username")} /></div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div><Label>WhatsApp number{admin ? "" : " (optional)"}</Label><input className="input w-full" {...f("phone")} /></div>
          <div><Label>Email{admin ? "" : " (optional)"}</Label><input className="input w-full" type="email" {...f("email")} /></div>
        </div>
        <div><Label>{person ? "New starting password (leave empty to keep)" : "Starting password"}</Label>
          <input className="input w-full" type="password" autoComplete="new-password" {...f("password")} />
          <p className="text-xs font-semibold text-slate-600 mt-1">They must choose their own at first sign-in. At least 10 characters, not their name or ID.</p></div>
        {person && (
          <label className="flex items-center gap-2 text-sm font-bold">
            <input type="checkbox" checked={v.active} onChange={(e) => setV({ ...v, active: e.target.checked })} /> Can sign in
            {!v.active && <span className="text-xs font-semibold text-slate-600"><Lock className="inline w-3 h-3" /> signed out everywhere on save</span>}
          </label>
        )}
        {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
        <div className="flex gap-2 justify-end">
          <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
          <button className="btn-primary" disabled={busy}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </div>
  );
}
