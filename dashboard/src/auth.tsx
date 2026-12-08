import { FormEvent, ReactNode, useEffect, useRef, useState } from "react";
import { KeyRound, ShieldCheck, X } from "lucide-react";
import { auth, onStepup, setKey, type SessionOut, type UserInfo } from "./api";
import logoPink from "./assets/pouchwale-logo-pink.png";

/** Field label in the PouchWale style. */
export function Label({ children, htmlFor }: { children: ReactNode; htmlFor?: string }) {
  return <label htmlFor={htmlFor} className="block mb-1.5 text-[11px] font-extrabold uppercase tracking-[0.06em] text-ink">{children}</label>;
}

function Shell({ eyebrow, title, sub, children }: { eyebrow: string; title: string; sub: ReactNode; children: ReactNode }) {
  return (
    <div className="min-h-full flex items-center justify-center p-6 bg-pw-pink">
      <div className="card w-full max-w-md !p-8 space-y-6 !shadow-xl">
        <img src={logoPink} alt="PouchWale" className="h-14 w-auto" draggable={false} />
        <div>
          <div className="pw-eyebrow">{eyebrow}</div>
          <h1 className="page-title mt-2">{title}</h1>
          <p className="page-sub">{sub}</p>
        </div>
        {children}
      </div>
    </div>
  );
}

/** Sign-in: first-time owner set-up, or password (+ a one-time code for owners and admins). */
export function SignIn({ onIn }: { onIn: (user: UserInfo) => void }) {
  const [setup, setSetup] = useState<boolean | null>(null);
  const [step, setStep] = useState<"password" | "code">("password");
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState<{ id: string; sentTo: string } | null>(null);
  const [form, setForm] = useState({ admin_key: "", name: "", username: "", phone: "", email: "", password: "", confirm: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => { auth.state().then((s) => setSetup(s.needs_setup)).catch(() => setSetup(false)); }, []);

  const done = (s: SessionOut) => { setKey(s.token); onIn(s.user); };
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };

  if (setup === null) return <div className="p-8 text-slate-600">Loading…</div>;

  if (setup) {
    const f = (k: keyof typeof form) => ({ value: form[k], onChange: (e: React.ChangeEvent<HTMLInputElement>) => setForm({ ...form, [k]: e.target.value }) });
    const submit = (e: FormEvent) => {
      e.preventDefault();
      if (form.password !== form.confirm) { setErr("The two passwords are not the same."); return; }
      run(async () => done(await auth.setup(form)));
    };
    return (
      <Shell eyebrow="First-time set-up" title="Create the owner" sub="Once this account exists, the ADMIN_KEY no longer opens the dashboard. Everyone signs in with their own account.">
        <form onSubmit={submit} className="space-y-4">
          <div><Label>Admin key (from the server's .env)</Label><input className="input w-full" type="password" autoComplete="off" {...f("admin_key")} /></div>
          <div className="grid grid-cols-2 gap-3">
            <div><Label>Your name</Label><input className="input w-full" {...f("name")} /></div>
            <div><Label>User ID</Label><input className="input w-full" placeholder="e.g. mihir" {...f("username")} /></div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div><Label>WhatsApp number</Label><input className="input w-full" placeholder="98765 43210" {...f("phone")} /></div>
            <div><Label>Email</Label><input className="input w-full" type="email" {...f("email")} /></div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div><Label>Password</Label><input className="input w-full" type="password" autoComplete="new-password" {...f("password")} /></div>
            <div><Label>Again</Label><input className="input w-full" type="password" autoComplete="new-password" {...f("confirm")} /></div>
          </div>
          <p className="text-xs font-semibold text-slate-600">At least 10 characters, letters and numbers mixed. Sign-in codes go to this WhatsApp number (or the email when WhatsApp cannot deliver).</p>
          {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
          <button className="btn-primary w-full !h-11" disabled={busy}>{busy ? "Creating…" : "Create owner account"}</button>
        </form>
      </Shell>
    );
  }

  if (step === "code" && challenge) {
    return (
      <Shell eyebrow="One-time code" title="Check your phone" sub={<>We sent a 6-digit code to <b>{challenge.sentTo}</b>. It expires in 5 minutes.</>}>
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(async () => done(await auth.otp(challenge.id, code))); }}>
          <div><Label htmlFor="otp">Code</Label>
            <input id="otp" className="input w-full !h-12 text-center text-2xl font-black tracking-[0.4em]" inputMode="numeric" autoComplete="one-time-code"
              maxLength={6} value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} autoFocus />
          </div>
          {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
          <button className="btn-primary w-full !h-11" disabled={busy || code.length !== 6}>{busy ? "Checking…" : "Sign in"}</button>
          <button type="button" className="btn-ghost w-full" onClick={() => { setStep("password"); setCode(""); setErr(null); }}>Back</button>
        </form>
      </Shell>
    );
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    run(async () => {
      const r = await auth.login(login.trim(), password);
      if (r.token && r.user) return done(r as SessionOut);
      setChallenge({ id: r.challenge_id || "", sentTo: r.sent_to || "" });
      setPassword("");
      setStep("code");
    });
  };
  return (
    <Shell eyebrow="Order Status Bot" title="Sign in" sub="Your WhatsApp number (or user ID) and password, then a one-time code. Employees reply to customers in the WATI dashboard.">
      <form onSubmit={submit} className="space-y-4">
        <div><Label htmlFor="login">WhatsApp number or user ID</Label><input id="login" className="input w-full !h-11" autoComplete="username" value={login} onChange={(e) => setLogin(e.target.value)} autoFocus /></div>
        <div><Label htmlFor="pw">Password</Label><input id="pw" className="input w-full !h-11" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} /></div>
        {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
        <button className="btn-primary w-full !h-11" disabled={busy || !login || !password}>{busy ? "Checking…" : "Continue"}</button>
      </form>
    </Shell>
  );
}

/** The password + code box for a dangerous action. Mounted once in App; `api.ts` calls it whenever
 *  the server answers 428 for an action, then retries the request with the approval. */
export function StepUpHost() {
  const [ask, setAsk] = useState<{ action: string; message: string; resolve: (t: string) => void; reject: (e: Error) => void } | null>(null);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [challenge, setChallenge] = useState<{ id: string; sentTo: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const askRef = useRef(ask);
  askRef.current = ask;

  useEffect(() => {
    onStepup((action, message) => new Promise<string>((resolve, reject) => {
      setPassword(""); setCode(""); setChallenge(null); setErr(null);
      setAsk({ action, message, resolve, reject });
    }));
    return () => onStepup(null);
  }, []);

  if (!ask) return null;
  const cancel = () => { ask.reject(new Error("Cancelled - nothing was changed.")); setAsk(null); };
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="fixed inset-0 z-50 bg-ink/50 grid place-items-center p-4" role="dialog" aria-modal="true">
      <div className="card w-full max-w-md !p-7 space-y-5 !shadow-xl">
        <div className="flex items-start gap-3">
          <div className="grid place-items-center w-11 h-11 rounded-full bg-pw-yellow border-2 border-ink shrink-0"><ShieldCheck className="w-5 h-5" strokeWidth={2.4} /></div>
          <div className="flex-1">
            <div className="pw-eyebrow">Confirm it's you</div>
            <div className="font-display font-black uppercase text-xl leading-none mt-1">Approve this action</div>
            <p className="text-sm font-semibold text-slate-700 mt-2">{ask.message}</p>
          </div>
          <button className="text-ink" onClick={cancel} aria-label="Cancel"><X className="w-5 h-5" /></button>
        </div>
        {!challenge ? (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); run(async () => {
            const r = await auth.stepupStart(ask.action, password);
            setChallenge({ id: r.challenge_id, sentTo: r.sent_to });
          }); }}>
            <div><Label htmlFor="su-pw">Your password</Label><input id="su-pw" className="input w-full" type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} autoFocus /></div>
            {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
            <div className="flex gap-2 justify-end"><button type="button" className="btn-ghost" onClick={cancel}>Cancel</button>
              <button className="btn-primary" disabled={busy || !password}><KeyRound className="w-4 h-4" /> Send me a code</button></div>
          </form>
        ) : (
          <form className="space-y-3" onSubmit={(e) => { e.preventDefault(); run(async () => {
            const r = await auth.stepupFinish(ask.action, challenge.id, code);
            ask.resolve(r.stepup_token);
            setAsk(null);
          }); }}>
            <div><Label htmlFor="su-code">Code sent to {challenge.sentTo}</Label>
              <input id="su-code" className="input w-full !h-12 text-center text-2xl font-black tracking-[0.4em]" inputMode="numeric" maxLength={6}
                value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} autoFocus /></div>
            {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
            <div className="flex gap-2 justify-end"><button type="button" className="btn-ghost" onClick={cancel}>Cancel</button>
              <button className="btn-primary" disabled={busy || code.length !== 6}>Approve</button></div>
          </form>
        )}
      </div>
    </div>
  );
}

/** Change your own password (and the first-time "you must change it" prompt). */
export function ChangePassword({ forced, onDone, onClose }: { forced?: boolean; onDone: (s: SessionOut) => void; onClose: () => void }) {
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (next !== again) { setErr("The two new passwords are not the same."); return; }
    setBusy(true); setErr(null);
    try { const s = await auth.changePassword(cur, next); setKey(s.token); onDone(s); }
    catch (e2) { setErr((e2 as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="fixed inset-0 z-50 bg-ink/50 grid place-items-center p-4" role="dialog" aria-modal="true">
      <form onSubmit={submit} className="card w-full max-w-md !p-7 space-y-4 !shadow-xl">
        <div className="pw-eyebrow">{forced ? "Before you start" : "Your account"}</div>
        <div className="font-display font-black uppercase text-2xl leading-none">{forced ? "Set your own password" : "Change password"}</div>
        {forced && <p className="text-sm font-semibold text-slate-700">Your account was given a starting password. Choose your own now - nobody else will know it.</p>}
        <div><Label>Current password</Label><input className="input w-full" type="password" autoComplete="current-password" value={cur} onChange={(e) => setCur(e.target.value)} /></div>
        <div><Label>New password</Label><input className="input w-full" type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} /></div>
        <div><Label>New password again</Label><input className="input w-full" type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} /></div>
        <p className="text-xs font-semibold text-slate-600">At least 10 characters, letters and numbers mixed, not your name or user ID. Your other sign-ins end.</p>
        {err && <div className="text-sm font-bold text-rose-700">{err}</div>}
        <div className="flex gap-2 justify-end">
          {!forced && <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>}
          <button className="btn-primary" disabled={busy || !cur || !next}>Save password</button>
        </div>
      </form>
    </div>
  );
}
