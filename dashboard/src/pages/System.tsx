import { ReactNode, useEffect, useState } from "react";
import { CheckCircle2, CloudUpload, Mail, Plus, RefreshCw, RotateCcw, Send, Trash2, XCircle } from "lucide-react";
import { api, system, type ConnField, type Recipient } from "../api";
import { Secret } from "../ConnectionFields";
import { Badge, Empty, ErrorBox, ago, fmt, usePoll } from "../ui";
import { Label } from "../auth";

type Tab = "alerts" | "security" | "backups" | "whatsapp" | "recovery" | "version";
const TABS: [Tab, string][] = [
  ["alerts", "Alert emails"], ["security", "Sign-in & security"], ["backups", "Backups"],
  ["whatsapp", "WhatsApp status"], ["recovery", "Auto-recovery"], ["version", "Version"],
];

/** Owner / admin controls: who is alerted about what, sign-in rules, backups, live status, releases. */
export default function SystemPage() {
  const [tab, setTab] = useState<Tab>(() => (new URLSearchParams(location.search).get("tab") as Tab) || "alerts");
  return (
    <>
      <div>
        <h1 className="page-title">System</h1>
        <p className="page-sub">Alerts, sign-in rules, backups, the WhatsApp connection and what version is running.</p>
      </div>
      <div className="flex flex-wrap gap-2">
        {TABS.map(([k, label]) => (
          <button key={k} onClick={() => { setTab(k); history.replaceState(null, "", `?tab=${k}`); }}
            className={`btn ${tab === k ? "bg-pw-pink text-white" : "bg-white text-ink hover:bg-pw-yellow"}`}>{label}</button>
        ))}
      </div>
      {tab === "alerts" && <Alerts />}
      {tab === "security" && <Security />}
      {tab === "backups" && <Backups />}
      {tab === "whatsapp" && <WhatsApp />}
      {tab === "recovery" && <Recovery />}
      {tab === "version" && <Version />}
    </>
  );
}

// ---------------- a small form over saved settings (the same store as Data sources) ----------------
type Spec = { key: string; label: string; hint?: ReactNode; kind?: "text" | "number" | "choice" | "secret" | "textarea"; labels?: Record<string, string> };

function SettingsForm({ title, specs, children }: { title: string; specs: Spec[]; children?: ReactNode }) {
  const [fields, setFields] = useState<Record<string, ConnField> | null>(null);
  const [vals, setVals] = useState<Record<string, unknown>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = () => api.connections().then((c) => {
    setFields(c.fields);
    setVals(Object.fromEntries(specs.map((s) => [s.key, c.fields[s.key]?.secret ? null : c.fields[s.key]?.value ?? ""])));
  });
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!fields) return <div className="card text-slate-600">Loading…</div>;
  const save = async () => {
    setBusy(true); setMsg(null); setErrors({});
    const values = Object.fromEntries(Object.entries(vals).filter(([, v]) => v !== null));
    try {
      const r = await api.saveConnections(values);
      if (r.ok) { setMsg("Saved."); load(); } else setErrors(r.errors);
    } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="card space-y-4">
      <div className="font-display font-black uppercase text-xl leading-none">{title}</div>
      <div className="grid md:grid-cols-2 gap-4">
        {specs.map((s) => {
          const f = fields[s.key];
          const v = vals[s.key];
          const set = (x: unknown) => setVals({ ...vals, [s.key]: x });
          return (
            <div key={s.key} className={s.kind === "textarea" || s.kind === "secret" ? "md:col-span-2" : ""}>
              <Label>{s.label}</Label>
              {s.kind === "secret" ? <Secret field={f} value={v as string | null} onChange={set} />
                : s.kind === "choice" ? (
                  <select className="input w-full" value={String(v ?? "")} onChange={(e) => set(e.target.value)}>
                    {(f?.choices || []).map((c) => <option key={c} value={c}>{s.labels?.[c] || c}</option>)}
                  </select>)
                : s.kind === "textarea" ? <textarea className="input w-full font-mono text-xs" rows={3} value={String(v ?? "")} onChange={(e) => set(e.target.value)} />
                : <input className={`input w-full ${s.kind === "number" ? "max-w-[10rem]" : ""}`} type={s.kind === "number" ? "number" : "text"}
                    value={String(v ?? "")} onChange={(e) => set(s.kind === "number" ? Number(e.target.value) : e.target.value)} />}
              {errors[s.key] && <div className="text-xs font-bold text-rose-700 mt-1">{errors[s.key]}</div>}
              {s.hint && <div className="text-xs font-semibold text-slate-600 mt-1">{s.hint}</div>}
            </div>
          );
        })}
      </div>
      {children}
      <div className="flex items-center gap-3">
        <button className="btn-primary" disabled={busy} onClick={save}>{busy ? "Saving…" : "Save"}</button>
        {msg && <span className="text-sm font-bold">{msg}</span>}
      </div>
    </div>
  );
}

// ---------------- alert emails ----------------
function Alerts() {
  const topics = usePoll(() => system.topics(), 0);
  const list = usePoll(() => system.recipients(), 0);
  const sent = usePoll(() => system.sentEmails(), 20000);
  const [draft, setDraft] = useState<{ email: string; name: string; topics: string[] }>({ email: "", name: "", topics: [] });
  const [err, setErr] = useState<string | null>(null);
  const [testTo, setTestTo] = useState("");
  const [testMsg, setTestMsg] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>) => {
    setErr(null);
    try { await fn(); list.reload(); } catch (e) { setErr((e as Error).message); }
  };
  const toggle = (r: Recipient, t: string) => act(() => system.saveRecipient({
    email: r.email, name: r.name || "", active: r.active,
    topics: r.topics.includes(t) ? r.topics.filter((x) => x !== t) : [...r.topics, t],
  }, r.id));
  const allTopics = topics.data || [];
  return (
    <>
      <SettingsForm title="How emails are sent" specs={[
        { key: "mail_provider", label: "Email service", kind: "choice", labels: { none: "not set up", brevo: "Brevo (API)", resend: "Resend (API)", smtp: "SMTP server" },
          hint: "Brevo / Resend send over HTTPS and work on Render. SMTP works with Google Workspace (app password) or your host's mail server." },
        { key: "mail_from", label: "From address", hint: "e.g. alerts@pouchwale.com - must be verified with the email service" },
        { key: "mail_from_name", label: "From name" },
        { key: "mail_api_key", label: "API key (Brevo / Resend)", kind: "secret" },
        { key: "smtp_host", label: "SMTP server" }, { key: "smtp_port", label: "SMTP port", kind: "number" },
        { key: "smtp_user", label: "SMTP user" },
        { key: "smtp_security", label: "SMTP security", kind: "choice", labels: { starttls: "STARTTLS (587)", ssl: "SSL (465)", none: "none" } },
        { key: "smtp_password", label: "SMTP password", kind: "secret" },
      ]}>
        <div className="flex flex-wrap items-center gap-2 border-t-2 border-slate-200 pt-4">
          <input className="input w-72" type="email" placeholder="send a test to…" value={testTo} onChange={(e) => setTestTo(e.target.value)} />
          <button className="btn-ghost" disabled={!testTo} onClick={async () => {
            setTestMsg(null);
            try { setTestMsg((await system.testEmail(testTo)).detail); } catch (e) { setTestMsg((e as Error).message); }
            sent.reload();
          }}><Send className="w-4 h-4" /> Send test</button>
          {testMsg && <span className="text-sm font-bold">{testMsg}</span>}
        </div>
      </SettingsForm>

      <div className="card space-y-4">
        <div className="font-display font-black uppercase text-xl leading-none">Who gets which alert</div>
        <p className="text-sm font-semibold text-slate-700">Tick, per address, the alerts it should receive. Each address gets its own email - nobody sees the others.</p>
        <ErrorBox msg={err || list.error} />
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead><tr><th className="th">Address</th>{allTopics.map((t) => <th key={t.key} className="th !text-center" title={t.label}>{t.key.replace("_", " ")}</th>)}<th className="th"></th></tr></thead>
            <tbody>
              {(list.data || []).map((r) => (
                <tr key={r.id}>
                  <td className="td"><div className="font-bold">{r.email}</div>{r.name && <div className="text-xs text-slate-600">{r.name}</div>}</td>
                  {allTopics.map((t) => (
                    <td key={t.key} className="td text-center"><input type="checkbox" className="w-4 h-4 accent-[#FE4587]" checked={r.topics.includes(t.key)} onChange={() => toggle(r, t.key)} /></td>
                  ))}
                  <td className="td text-right"><button className="btn-ghost !px-3" title="Remove" onClick={() => act(() => system.removeRecipient(r.id))}><Trash2 className="w-4 h-4" /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {!list.data?.length && <Empty>No addresses yet - nobody is told when something goes wrong.</Empty>}
        </div>
        <div className="border-t-2 border-slate-200 pt-4 space-y-3">
          <div className="flex flex-wrap gap-2">
            <input className="input w-72" type="email" placeholder="email address" value={draft.email} onChange={(e) => setDraft({ ...draft, email: e.target.value })} />
            <input className="input w-48" placeholder="name (optional)" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
          </div>
          <div className="grid md:grid-cols-2 gap-1.5">
            {allTopics.map((t) => (
              <label key={t.key} className="flex items-start gap-2 text-sm font-semibold">
                <input type="checkbox" className="mt-0.5 w-4 h-4 accent-[#FE4587]" checked={draft.topics.includes(t.key)}
                  onChange={() => setDraft({ ...draft, topics: draft.topics.includes(t.key) ? draft.topics.filter((x) => x !== t.key) : [...draft.topics, t.key] })} />
                {t.label}
              </label>
            ))}
          </div>
          <button className="btn-primary" disabled={!draft.email || !draft.topics.length} onClick={() => act(async () => {
            await system.saveRecipient({ email: draft.email, name: draft.name, topics: draft.topics, active: true });
            setDraft({ email: "", name: "", topics: [] });
          })}><Plus className="w-4 h-4" /> Add address</button>
        </div>
      </div>

      <div className="card !p-0 overflow-x-auto">
        <div className="px-5 py-3 font-display font-black uppercase text-xl leading-none">Emails sent</div>
        <table className="w-full">
          <thead><tr><th className="th">When</th><th className="th">To</th><th className="th">Subject</th><th className="th">Result</th></tr></thead>
          <tbody>{(sent.data || []).slice(0, 50).map((m) => (
            <tr key={m.id}><td className="td whitespace-nowrap">{fmt(m.at)}</td><td className="td text-sm">{m.to}</td><td className="td text-sm">{m.subject}</td>
              <td className="td">{m.ok ? <Badge tone="green">sent</Badge> : <span title={m.error || ""}><Badge tone="red">not sent</Badge><div className="text-[11px] text-slate-600 max-w-[260px]">{m.error}</div></span>}</td></tr>
          ))}</tbody>
        </table>
        {!sent.data?.length && <Empty>No email sent yet.</Empty>}
      </div>
    </>
  );
}

// ---------------- sign-in & security ----------------
function Security() {
  return (
    <>
      <SettingsForm title="Sign-in codes for owners and admins" specs={[
        { key: "otp_channel", label: "Send the code by", kind: "choice", labels: { whatsapp: "WhatsApp (email if WhatsApp fails)", email: "email only" } },
        { key: "otp_template_name", label: "WhatsApp template name", hint: <>An approved <b>Authentication</b> template in WATI, e.g. <span className="font-mono">admin_login_code</span>. Its text: “{"{{1}}"} is your verification code.” Create it under WhatsApp templates, wait for Meta's approval.</> },
        { key: "otp_template_param", label: "Template parameter holding the code", hint: "Usually 1" },
      ]} />
      <SettingsForm title="Lockout and sessions" specs={[
        { key: "login_max_attempts", label: "Wrong attempts before locking", kind: "number" },
        { key: "lockout_minutes", label: "Locked for (minutes)", kind: "number" },
        { key: "session_idle_minutes", label: "Sign out after idle (minutes)", kind: "number" },
        { key: "session_max_hours", label: "Sign out after at most (hours)", kind: "number" },
      ]} />
      <SettingsForm title="Test mode" specs={[
        { key: "workflow_test_numbers", label: "Test numbers", kind: "textarea",
          hint: "One per line or comma-separated, with country code (91…). While the bot is OFFLINE only these numbers get replies; they also see published workflows before everyone does." },
      ]} />
      <div className="card text-sm font-semibold text-slate-700 space-y-2">
        <div className="font-display font-black uppercase text-xl leading-none text-ink">Protecting the server itself</div>
        <p>Stopping or deleting the server happens in Render's own website, which this app cannot lock. Do this once:</p>
        <ul className="list-disc pl-5 space-y-1">
          <li>Render -&gt; Account settings -&gt; <b>Two-factor authentication</b>: turn it on for every person with access.</li>
          <li>Render -&gt; Workspace -&gt; Members: keep only the people who must deploy.</li>
          <li>Tick <b>security</b> for your address under Alert emails: every server start and stop is emailed, so an unexpected one is noticed at once.</li>
        </ul>
      </div>
    </>
  );
}

// ---------------- backups ----------------
function Backups() {
  const st = usePoll(() => system.backups(), 30000);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<string>) => {
    setBusy(true); setMsg(null);
    try { setMsg(await fn()); } catch (e) { setMsg((e as Error).message); } finally { setBusy(false); st.reload(); }
  };
  return (
    <>
      <SettingsForm title="Google Drive (off-site copy)" specs={[
        { key: "gdrive_service_account", label: "Service account key (the whole JSON file)", kind: "secret" },
        { key: "gdrive_folder_id", label: "Folder ID", hint: "The last part of the folder's address in Drive. The folder must be in a Shared Drive, with the service account's email added as Content manager." },
        { key: "db_backup_time", label: "Daily at (India time)", hint: "24-hour, e.g. 02:00" },
        { key: "db_backup_keep_days", label: "Keep for (days)", kind: "number" },
      ]}>
        <details className="text-sm font-semibold text-slate-700">
          <summary className="cursor-pointer font-extrabold text-ink">How to set this up (10 minutes, once)</summary>
          <ol className="list-decimal pl-5 mt-2 space-y-1">
            <li>console.cloud.google.com -&gt; new project -&gt; APIs &amp; Services -&gt; enable <b>Google Drive API</b>.</li>
            <li>IAM &amp; Admin -&gt; Service accounts -&gt; Create. Open it -&gt; Keys -&gt; Add key -&gt; JSON. Paste the downloaded file above.</li>
            <li>drive.google.com -&gt; Shared drives -&gt; New (needs Google Workspace). Manage members -&gt; add the service account's email as <b>Content manager</b>.</li>
            <li>Make a folder inside it, open it, copy the ID from the address bar, paste above. Save, then <b>Test</b>.</li>
          </ol>
          <p className="mt-2">A folder in someone's personal "My Drive" does not work: since 2024 Google gives service accounts no storage of their own.</p>
        </details>
      </SettingsForm>
      <div className="card space-y-4">
        <div className="flex flex-wrap items-center gap-2">
          <div className="font-display font-black uppercase text-xl leading-none mr-auto">Backups</div>
          <button className="btn-ghost" disabled={busy} onClick={() => run(async () => (await system.backupTest()).detail)}><CheckCircle2 className="w-4 h-4" /> Test</button>
          <button className="btn-primary" disabled={busy} onClick={() => run(async () => { const r = await system.backupRun(); return r.ok ? r.notes.join(" | ") : r.error || "failed"; })}>
            <CloudUpload className="w-4 h-4" /> Back up now</button>
        </div>
        {msg && <div className="text-sm font-bold">{msg}</div>}
        <ErrorBox msg={st.data?.error || st.error} />
        <p className="text-sm font-semibold text-slate-700">Every day at {st.data?.time} India time the whole database is saved to Drive, and every changed order / customer file as it arrives. Kept {st.data?.keep_days} days.</p>
        <table className="w-full">
          <thead><tr><th className="th">Backup file</th><th className="th">Size</th><th className="th">Made</th><th className="th"></th></tr></thead>
          <tbody>{(st.data?.files || []).map((f) => (
            <tr key={f.id}><td className="td font-mono text-xs">{f.name}</td><td className="td text-sm">{Math.round(f.size / 1024)} KB</td><td className="td text-sm">{fmt(f.created)}</td>
              <td className="td text-right"><button className="btn-ghost" onClick={() => {
                if (confirm(`Restore ${f.name}? All current data (customers, orders, chats, settings, workflows) is REPLACED by this backup. A copy of the current data is saved first. The activity log is never replaced.`))
                  run(async () => { const r = await system.restore(f.id); return `Restored: ${Object.entries(r.restored).map(([k, n]) => `${k} ${n}`).join(", ")}`; });
              }}><RotateCcw className="w-4 h-4" /> Restore</button></td></tr>
          ))}</tbody>
        </table>
        {!st.data?.files.length && <Empty>No backups in Drive yet.</Empty>}
        <label className="flex items-center gap-2 text-sm font-semibold">
          Restore from a file you downloaded:
          <input type="file" accept=".gz,.json" onChange={(e) => {
            const file = e.target.files?.[0];
            if (file && confirm(`Restore ${file.name}? All current data is REPLACED.`))
              run(async () => { const r = await system.restoreUpload(file); return `Restored: ${Object.keys(r.restored).length} tables`; });
          }} />
        </label>
      </div>
      <div className="card !p-0 overflow-x-auto">
        <div className="px-5 py-3 font-display font-black uppercase text-xl leading-none">Recent runs</div>
        <table className="w-full"><tbody>{(st.data?.runs || []).map((r) => (
          <tr key={r.id}><td className="td whitespace-nowrap">{fmt(r.at)}</td><td className="td">{r.ok ? <Badge tone="green">saved</Badge> : <Badge tone="red">failed</Badge>}</td>
            <td className="td text-sm">{r.ok ? r.notes.join(" | ") : r.error}</td></tr>
        ))}</tbody></table>
      </div>
    </>
  );
}

// ---------------- WhatsApp live status ----------------
export function watiTone(state: string): { label: string; cls: string } {
  return state === "up" ? { label: "WhatsApp connected", cls: "bg-emerald-50 text-emerald-800" }
    : state === "down" ? { label: "WhatsApp DOWN", cls: "bg-pw-orange text-white" }
      : state === "simulated" ? { label: "WhatsApp simulated", cls: "bg-pw-yellow text-ink" }
        : { label: "WhatsApp: checking", cls: "bg-slate-100 text-ink" };
}

function WhatsApp() {
  const live = usePoll(() => system.wati(), 5000);
  const hist = usePoll(() => system.watiHistory(), 15000);
  const [busy, setBusy] = useState(false);
  const s = live.data;
  const t = watiTone(s?.state || "unknown");
  return (
    <>
      <div className="card space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <span className={`badge !text-sm !py-1.5 !px-4 border-2 border-ink ${t.cls}`}>{s?.state === "up" ? <CheckCircle2 className="w-4 h-4" /> : <XCircle className="w-4 h-4" />} {t.label}</span>
          <span className="text-sm font-semibold text-slate-700">since {fmt(s?.since)}</span>
          <button className="btn-ghost ml-auto" disabled={busy} onClick={async () => { setBusy(true); try { await system.watiCheck(); } finally { setBusy(false); live.reload(); hist.reload(); } }}>
            <RefreshCw className="w-4 h-4" /> Check now</button>
        </div>
        {s?.reason && <p className="text-sm font-semibold text-slate-700">{s.reason}</p>}
        <div className="grid sm:grid-cols-4 gap-3 text-sm">
          <Fact label="Last worked" value={ago(s?.last_ok_at)} /><Fact label="Last failed" value={ago(s?.last_fail_at)} />
          <Fact label="Last customer message in" value={ago(s?.last_inbound_at)} /><Fact label="Last check" value={ago(s?.last_check_at)} />
        </div>
        <p className="text-xs font-semibold text-slate-600">Live: every message sent or received updates this at once. When nothing is happening, a light check runs every minute (Settings: WATI check interval).</p>
      </div>
      <div className="card !p-0 overflow-x-auto">
        <div className="px-5 py-3 font-display font-black uppercase text-xl leading-none">History</div>
        <table className="w-full"><tbody>{(hist.data || []).map((h, i) => (
          <tr key={i}><td className="td whitespace-nowrap">{fmt(h.at)}</td><td className="td"><span className={`badge border-2 border-ink ${watiTone(h.state).cls}`}>{h.state}</span></td><td className="td text-sm">{h.reason}</td></tr>
        ))}</tbody></table>
        {!hist.data?.length && <Empty>No changes recorded yet.</Empty>}
      </div>
    </>
  );
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return <div className="rounded-xl border-2 border-ink px-3 py-2"><div className="text-[11px] font-extrabold uppercase tracking-[0.06em] text-slate-600">{label}</div><div className="font-bold">{value}</div></div>;
}

// ---------------- auto-recovery ----------------
function Recovery() {
  const st = usePoll(() => system.recovery(), 10000);
  return (
    <>
      <div className="card space-y-3">
        <div className="font-display font-black uppercase text-xl leading-none">Imports right now</div>
        {Object.entries(st.data?.imports || {}).map(([kind, s]) => (
          <div key={kind} className="flex flex-wrap items-center gap-3 border-b border-slate-200 pb-2">
            <span className="font-extrabold w-28">{kind === "orders" ? "Order data" : "Customer list"}</span>
            {s.failing ? <Badge tone="red">{s.gave_up ? "failing - retries used up" : `retrying (${s.retries_done} of ${st.data?.retry_minutes.length})`}</Badge> : <Badge tone="green">working</Badge>}
            {s.next_retry_at && <span className="text-sm font-semibold">next try {fmt(s.next_retry_at)}</span>}
            {s.last_error && <span className="text-xs text-slate-600 basis-full">{s.last_error}</span>}
          </div>
        ))}
      </div>
      <SettingsForm title="Retry rule" specs={[
        { key: "import_retry_minutes", label: "Minutes before each retry", hint: "1,3,5 = retry after 1 minute, then 3, then 5. An email goes out at the FIRST failure, again if every retry fails, and when it works again." },
        { key: "wati_probe_seconds", label: "WATI check interval when idle (seconds)", kind: "number" },
      ]} />
    </>
  );
}

// ---------------- version ----------------
function Version() {
  const v = usePoll(() => system.version(), 0);
  return (
    <div className="card space-y-4">
      <div className="flex items-baseline gap-3">
        <div className="font-display font-black uppercase text-3xl leading-none">v{v.data?.version}</div>
        <span className="text-sm font-semibold text-slate-700">released {v.data?.released}{v.data?.commit ? ` | commit ${v.data.commit}` : ""}{v.data?.branch ? ` | branch ${v.data.branch}` : ""}</span>
      </div>
      {(v.data?.changes || []).map((r) => (
        <div key={r.version}>
          <div className="font-extrabold">v{r.version} <span className="text-slate-600 font-semibold">({r.date})</span></div>
          <ul className="mt-1 space-y-1">{r.items.map((i, n) => <li key={n} className="text-sm font-semibold flex gap-2"><span className="text-pw-pink font-black">•</span>{i}</li>)}</ul>
        </div>
      ))}
      <div className="text-xs font-semibold text-slate-600 flex items-center gap-1"><Mail className="w-3.5 h-3.5" /> Every server start and stop is emailed to the security list, with the version.</div>
    </div>
  );
}
