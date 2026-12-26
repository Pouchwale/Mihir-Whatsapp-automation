import { ReactNode, useEffect, useState } from "react";
import { CheckCircle2, CloudUpload, Mail, Plus, RefreshCw, RotateCcw, Send, Trash2, XCircle } from "lucide-react";
import { api, system, type ConnField, type Recipient } from "../api";
import { Secret } from "../ConnectionFields";
import { Badge, Empty, ErrorBox, ago, fmt, usePoll, Ago } from "../ui";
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
type Method = "gmail" | "brevo" | "resend" | "smtp";
const METHODS: { key: Method; title: string; blurb: string }[] = [
  { key: "gmail", title: "Gmail / Google Workspace", blurb: "Your Gmail address and an app password. Free." },
  { key: "brevo", title: "Brevo", blurb: "Free 300 emails a day. Works on Render's free plan." },
  { key: "resend", title: "Resend", blurb: "Free 3,000 a month. Needs your own domain." },
  { key: "smtp", title: "Other mail server", blurb: "Your host's SMTP server." },
];
const GMAIL_HOSTS = ["smtp.gmail.com", "smtp.googlemail.com"];

/** Email in three steps: pick the service, fill the two or three boxes it needs, send a test. */
function EmailSetup({ onTested }: { onTested: () => void }) {
  const [fields, setFields] = useState<Record<string, ConnField> | null>(null);
  const [method, setMethod] = useState<Method | null>(null);
  const [v, setV] = useState<Record<string, string>>({});
  const [secret, setSecret] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [testTo, setTestTo] = useState("");
  const [test, setTest] = useState<{ ok: boolean; detail: string } | null>(null);

  const load = () => api.connections().then((c) => {
    const f = c.fields;
    setFields(f);
    const val = (k: string) => String(f[k]?.value ?? "");
    const provider = val("mail_provider");
    const now: Method | null = provider === "smtp" ? (GMAIL_HOSTS.includes(val("smtp_host").toLowerCase()) ? "gmail" : "smtp")
      : provider === "brevo" || provider === "resend" ? provider : null;
    setMethod((m) => m ?? now ?? "gmail");
    setV({ mail_from: val("mail_from"), mail_from_name: val("mail_from_name"), smtp_host: val("smtp_host"),
      smtp_port: val("smtp_port") || "587", smtp_user: val("smtp_user"), smtp_security: val("smtp_security") || "starttls" });
    setTestTo((t) => t || val("mail_from"));
  });
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
  if (!fields || !method) return <div className="card text-slate-600">Loading…</div>;

  const val = (k: string) => String(fields[k]?.value ?? "");
  const provider = val("mail_provider");
  const current = provider === "none" || !provider ? "not set up"
    : provider === "smtp" && GMAIL_HOSTS.includes(val("smtp_host").toLowerCase()) ? `Gmail, as ${val("mail_from")}`
      : `${provider === "smtp" ? "mail server " + val("smtp_host") : provider}, from ${val("mail_from") || "?"}`;
  const secretKey = method === "brevo" || method === "resend" ? "mail_api_key" : "smtp_password";
  const secretSet = !!fields[secretKey]?.is_set && (method === "gmail" ? provider === "smtp" : true);
  const set = (k: string, x: string) => setV({ ...v, [k]: x });

  const save = async () => {
    setBusy(true); setSaved(null); setErrors({}); setTest(null);
    const values: Record<string, unknown> = { mail_from: v.mail_from.trim(), mail_from_name: v.mail_from_name.trim() || "PouchWale Order Bot" };
    if (method === "gmail") Object.assign(values, { mail_provider: "smtp", smtp_host: "smtp.gmail.com", smtp_port: 587, smtp_security: "starttls", smtp_user: v.mail_from.trim() });
    else if (method === "smtp") Object.assign(values, { mail_provider: "smtp", smtp_host: v.smtp_host.trim(), smtp_port: Number(v.smtp_port) || 587, smtp_security: v.smtp_security, smtp_user: v.smtp_user.trim() });
    else values.mail_provider = method;
    if (secret !== null) values[secretKey] = method === "gmail" ? secret.replace(/\s+/g, "") : secret;
    try {
      const r = await api.saveConnections(values);
      if (r.ok) { setSaved("Saved. Now send yourself a test below."); setSecret(null); await load(); }
      else setErrors(r.errors);
    } catch (e) { setSaved((e as Error).message); } finally { setBusy(false); }
  };
  const sendTest = async () => {
    setBusy(true); setTest(null);
    try { setTest(await system.testEmail(testTo.trim())); } catch (e) { setTest({ ok: false, detail: (e as Error).message }); }
    finally { setBusy(false); onTested(); }
  };
  const err = (k: string) => errors[k] && <div className="text-xs font-bold text-rose-700 mt-1">{errors[k]}</div>;

  return (
    <div className="card space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="font-display font-black uppercase text-xl leading-none">How alert emails are sent</div>
        <div className="text-sm font-bold">Now: <span className={provider && provider !== "none" ? "text-green-800" : "text-orange-800"}>{current}</span></div>
      </div>

      <div>
        <div className="text-xs font-extrabold uppercase tracking-[0.04em] mb-2">1. Choose the email service</div>
        <div className="grid sm:grid-cols-2 xl:grid-cols-4 gap-2">
          {METHODS.map((m) => (
            <button key={m.key} type="button" onClick={() => { setMethod(m.key); setSecret(null); setSaved(null); setTest(null); }}
              className={`text-left rounded-xl border-2 border-ink px-3 py-2 ${method === m.key ? "bg-pw-yellow shadow-card" : "bg-white hover:bg-slate-50"}`}>
              <div className="font-extrabold text-sm">{m.title}</div>
              <div className="text-xs font-semibold text-slate-600">{m.blurb}</div>
            </button>
          ))}
        </div>
      </div>

      <div className="space-y-3">
        <div className="text-xs font-extrabold uppercase tracking-[0.04em]">2. Fill in {method === "gmail" ? "your Gmail details" : "the details"}</div>
        {method === "gmail" && (
          <ol className="list-decimal pl-5 text-sm font-semibold text-slate-700 space-y-0.5">
            <li>Open <a className="underline" href="https://myaccount.google.com/signinoptions/twosv" target="_blank" rel="noreferrer">2-Step Verification</a> for the Gmail account and turn it on (once).</li>
            <li>Open <a className="underline" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noreferrer">App passwords</a>, type a name such as <b>Order bot</b>, press Create.</li>
            <li>Copy the 16 letters Google shows and paste them below. Your normal Gmail password does not work here.</li>
          </ol>
        )}
        {method === "brevo" && <p className="text-sm font-semibold text-slate-700">In Brevo: Settings &rarr; SMTP &amp; API &rarr; API keys &rarr; Generate. The From address must be a sender you verified in Brevo (Senders &amp; IP).</p>}
        {method === "resend" && <p className="text-sm font-semibold text-slate-700">In Resend: verify your domain, then API Keys &rarr; Create. The From address must be on that domain.</p>}
        <div className="grid md:grid-cols-2 gap-4">
          <div>
            <Label>{method === "gmail" ? "Gmail address" : "From address"}</Label>
            <input className="input w-full" type="email" placeholder={method === "gmail" ? "you@gmail.com or you@pouchwale.com" : "alerts@pouchwale.com"}
              value={v.mail_from} onChange={(e) => set("mail_from", e.target.value)} />
            {err("mail_from")}
          </div>
          <div>
            <Label>Name shown as the sender</Label>
            <input className="input w-full" placeholder="PouchWale Order Bot" value={v.mail_from_name} onChange={(e) => set("mail_from_name", e.target.value)} />
          </div>
          {method === "smtp" && (
            <>
              <div><Label>Mail server</Label><input className="input w-full" placeholder="mail.yourhost.com" value={v.smtp_host} onChange={(e) => set("smtp_host", e.target.value)} />{err("smtp_host")}</div>
              <div className="flex gap-3">
                <div><Label>Port</Label><input className="input w-24" type="number" value={v.smtp_port} onChange={(e) => set("smtp_port", e.target.value)} /></div>
                <div className="flex-1"><Label>Security</Label>
                  <select className="input w-full" value={v.smtp_security} onChange={(e) => set("smtp_security", e.target.value)}>
                    <option value="starttls">STARTTLS (port 587)</option><option value="ssl">SSL (port 465)</option><option value="none">none</option>
                  </select></div>
              </div>
              <div><Label>User name</Label><input className="input w-full" value={v.smtp_user} onChange={(e) => set("smtp_user", e.target.value)} /></div>
            </>
          )}
          <div className={method === "smtp" ? "" : "md:col-span-2"}>
            <Label>{method === "gmail" ? "App password (16 letters)" : method === "smtp" ? "Password" : "API key"}</Label>
            <Secret field={secretSet ? fields[secretKey] : { ...fields[secretKey], is_set: false }} value={secret} onChange={setSecret}
              placeholder={method === "gmail" ? "abcd efgh ijkl mnop" : ""} />
            {err(secretKey)}
          </div>
        </div>
        {method === "gmail" && (
          <p className="text-xs font-semibold text-slate-600">
            Gmail sends through smtp.gmail.com (port 587) - filled in for you. Note: Render's <b>free</b> plan blocks email ports, so
            Gmail works on this PC and on a paid Render plan; on the free plan use Brevo.
          </p>
        )}
        <div className="flex items-center gap-3">
          <button className="btn-primary" disabled={busy || !v.mail_from.trim() || (!secretSet && !secret)} onClick={save}>{busy ? "Saving…" : "Save"}</button>
          {saved && <span className="text-sm font-bold">{saved}</span>}
        </div>
      </div>

      <div className="border-t-2 border-slate-200 pt-4 space-y-2">
        <div className="text-xs font-extrabold uppercase tracking-[0.04em]">3. Send yourself a test</div>
        <div className="flex flex-wrap items-center gap-2">
          <input className="input w-72" type="email" placeholder="your email address" value={testTo} onChange={(e) => setTestTo(e.target.value)} />
          <button className="btn-ghost" disabled={busy || !testTo.trim() || !provider || provider === "none"} onClick={sendTest}><Send className="w-4 h-4" /> Send test</button>
        </div>
        {test && (
          <div className={`rounded-lg border-2 px-3 py-2 text-sm font-bold flex gap-2 ${test.ok ? "border-green-700 bg-green-50 text-green-800" : "border-rose-700 bg-rose-50 text-rose-800"}`}>
            {test.ok ? <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" /> : <XCircle className="w-4 h-4 shrink-0 mt-0.5" />}
            <span>{test.ok ? `${test.detail} Check the inbox (and the spam folder).` : test.detail}</span>
          </div>
        )}
      </div>
    </div>
  );
}

function Alerts() {
  const topics = usePoll(() => system.topics(), 0);
  const list = usePoll(() => system.recipients(), 0);
  const sent = usePoll(() => system.sentEmails(), 20000);
  const [draft, setDraft] = useState<{ email: string; name: string; topics: string[] }>({ email: "", name: "", topics: [] });
  const [err, setErr] = useState<string | null>(null);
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
      <EmailSetup onTested={sent.reload} />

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
        { key: "otp_template_name", label: "WhatsApp template name", hint: <>An approved <b>Authentication</b> template in WATI, e.g. <span className="font-mono">admin_login_code</span>. Its text: “{"{{1}}"} is your verification code.” Create it in WATI and wait for Meta's approval; it then shows under WhatsApp templates.</> },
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
          <Fact label="Last worked" value=<Ago at={s?.last_ok_at} /> /><Fact label="Last failed" value=<Ago at={s?.last_fail_at} /> />
          <Fact label="Last customer message in" value=<Ago at={s?.last_inbound_at} /> /><Fact label="Last check" value=<Ago at={s?.last_check_at} /> />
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
