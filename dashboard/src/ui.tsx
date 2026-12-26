import { ReactNode, useEffect, useRef, useState } from "react";

export function fmt(dt: string | null | undefined): string {
  if (!dt) return "—";
  const d = new Date(dt.endsWith("Z") || dt.includes("+") ? dt : dt + "Z");
  if (isNaN(d.getTime())) return dt;
  return d.toLocaleString(undefined, { dateStyle: "short", timeStyle: "medium" });
}
const ms = (dt: string) => new Date(dt.endsWith("Z") || dt.includes("+") ? dt : dt + "Z").getTime();

/** A length of time in words: "45s", "4m 12s", "3h 5m", "2d 4h". */
export function dur(seconds: number | null | undefined): string {
  if (seconds == null || isNaN(seconds)) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
  return `${Math.floor(s / 86400)}d ${Math.floor((s % 86400) / 3600)}h`;
}
export function ago(dt: string | null | undefined): string {
  if (!dt) return "never";
  const d = ms(dt);
  if (isNaN(d)) return "—";
  return `${dur((Date.now() - d) / 1000)} ago`;
}

// One clock for the whole dashboard: every live time on screen moves on the same second, and the
// clock stops when nothing on the page shows one.
const ticks = new Set<() => void>();
let clock: number | undefined;
/** Re-renders the caller every second. */
export function useNow(): number {
  const [, setN] = useState(0);
  useEffect(() => {
    const tick = () => setN((n) => n + 1);
    ticks.add(tick);
    if (clock === undefined) clock = window.setInterval(() => ticks.forEach((t) => t()), 1000);
    return () => {
      ticks.delete(tick);
      if (!ticks.size && clock !== undefined) { clearInterval(clock); clock = undefined; }
    };
  }, []);
  return Date.now();
}
/** "4m 12s ago", counting up every second; the exact time on hover. */
export function Ago({ at, empty = "never" }: { at: string | null | undefined; empty?: ReactNode }) {
  useNow();
  if (!at) return <>{empty}</>;
  return <span title={fmt(at)}>{ago(at)}</span>;
}
/** "in 3m 10s", counting down every second. */
export function Until({ at }: { at: string | null | undefined }) {
  useNow();
  return <span title={at ? fmt(at) : undefined}>{until(at)}</span>;
}
/** How long since `from` (or between `from` and `to`), counting up while it is still going. */
export function Elapsed({ from, to }: { from: string | null | undefined; to?: string | null }) {
  useNow();
  if (!from) return <>—</>;
  return <>{dur(((to ? ms(to) : Date.now()) - ms(from)) / 1000)}</>;
}
/** Time left until a moment in the future: "in 4m". `ago` cannot do this - it rounds the future to 0s. */
export function until(dt: string | null | undefined): string {
  if (!dt) return "—";
  const left = Math.round((ms(dt) - Date.now()) / 1000);
  if (isNaN(left)) return "—";
  if (left <= 0) return "due now";
  return `in ${dur(left)}`;
}

// --- Unsaved edits -------------------------------------------------------------------------
// Every editor with unsaved changes registers here. While any is registered, closing the tab and
// clicking a link inside the dashboard both ask first, and in-page switches can call confirmLeave().
const LEAVE_MSG = "You have changes that are not saved. Leave without saving?";
const dirtyEditors = new Set<symbol>();

const warnUnload = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ""; };
const guardLinks = (e: MouseEvent) => {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const a = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
  if (!a || (a.target && a.target !== "_self") || a.hasAttribute("download")) return;
  if (a.origin !== location.origin) return;
  if (a.pathname === location.pathname && a.search === location.search) return;
  if (!window.confirm(LEAVE_MSG)) { e.preventDefault(); e.stopPropagation(); }
};

/** True when nothing is unsaved, or the user agreed to drop the unsaved changes. */
export function confirmLeave(): boolean {
  return dirtyEditors.size === 0 || window.confirm(LEAVE_MSG);
}

/** Ask before an unsaved edit is lost: on closing/reloading the tab and on any in-app link. */
export function useUnsavedGuard(dirty: boolean) {
  useEffect(() => {
    if (!dirty) return;
    const id = Symbol("editor");
    if (dirtyEditors.size === 0) {
      window.addEventListener("beforeunload", warnUnload);
      document.addEventListener("click", guardLinks, true);
    }
    dirtyEditors.add(id);
    return () => {
      dirtyEditors.delete(id);
      if (dirtyEditors.size === 0) {
        window.removeEventListener("beforeunload", warnUnload);
        document.removeEventListener("click", guardLinks, true);
      }
    };
  }, [dirty]);
}

// When the dashboard last heard from the server, for the Live mark in the top bar.
export const sync = { ok: 0, failed: 0 };

/** Loads now, then every `ms`. Paused while the browser tab is hidden (nobody is looking, and the
 *  server is spared), and loaded again the moment the tab is shown. */
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: unknown[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);
  const load = async () => {
    try {
      const d = await fn();
      if (alive.current) {
        setData(d);
        setError(null);
      }
      sync.ok = Date.now();
    } catch (e) {
      if (alive.current) setError((e as Error).message);
      sync.failed = Date.now();
    } finally {
      if (alive.current) setLoading(false);
    }
  };
  useEffect(() => {
    alive.current = true;
    load();
    const id = ms > 0 ? setInterval(() => { if (!document.hidden) load(); }, ms) : undefined;
    const shown = () => { if (ms > 0 && !document.hidden) load(); };
    document.addEventListener("visibilitychange", shown);
    return () => {
      alive.current = false;
      if (id) clearInterval(id);
      document.removeEventListener("visibilitychange", shown);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { data, error, loading, reload: load };
}

export function Badge({ children, tone = "slate" }: { children: ReactNode; tone?: string }) {
  const map: Record<string, string> = {
    slate: "bg-slate-100 text-ink",
    green: "bg-emerald-100 text-emerald-800",
    red: "bg-rose-100 text-rose-800",
    amber: "bg-pw-yellow text-ink",
    blue: "bg-sky-100 text-sky-800",
    violet: "bg-pink-100 text-pink-800",
  };
  return <span className={`badge ${map[tone] || map.slate}`}>{children}</span>;
}

export const STEP_TONE: Record<string, string> = { START: "slate", LANG: "slate", MENU: "blue", AWAIT_SO: "blue", CONFIRM: "amber", AWAIT_FG: "violet", DONE: "green", FAILED: "red" };
export const OUTCOME_TONE: Record<string, string> = {
  status_delivered: "green", welcome: "slate", ask_language: "slate", menu: "blue", contact: "blue", ask_so: "blue", ask_fg: "violet", confirm: "amber", not_found: "amber",
  verify_failed: "red", mismatch: "red", service_down: "red", rate_limited: "red", bye: "slate", custom: "blue",
  agent: "violet", with_agent: "violet", workflow: "blue", workflow_ai: "violet",
};

export function Stat({ label, value, sub, tone }: { label: string; value: ReactNode; sub?: ReactNode; tone?: string }) {
  return (
    <div className="card h-full flex flex-col">
      <div className="text-[11px] font-extrabold uppercase tracking-[0.06em] text-slate-600 min-h-[2.4em] leading-snug">{label}</div>
      <div className={`font-display font-black text-4xl leading-none mt-2 ${tone === "red" ? "text-rose-600" : tone === "amber" ? "text-amber-700" : tone === "green" ? "text-emerald-600" : "text-ink"}`}>{value}</div>
      {sub && <div className="text-xs font-semibold text-slate-600 mt-1.5">{sub}</div>}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="text-sm text-slate-500 py-8 text-center">{children}</div>;
}

export function ErrorBox({ msg }: { msg: string | null }) {
  if (!msg) return null;
  return <div className="rounded-xl bg-rose-50 border-2 border-rose-600 text-rose-800 text-sm font-bold px-3 py-2">{msg}</div>;
}

/** Shows invisible differences between two strings (trailing spaces, case, NBSP). */
export function Diff({ a, b }: { a: string; b: string }) {
  const show = (s: string) =>
    s.split("").map((ch, i) => {
      const other = b === s ? a[i] : b[i];
      const same = other === ch;
      let disp = ch;
      let title = "";
      if (ch === " ") { disp = "␣"; title = "space"; }
      else if (ch === " ") { disp = "⍽"; title = "non-breaking space"; }
      else if (ch === "\t") { disp = "⇥"; title = "tab"; }
      return (
        <span key={i} title={title} className={same ? "" : "bg-rose-200 text-rose-900 rounded-sm"}>{disp}</span>
      );
    });
  return (
    <div className="font-mono text-xs space-y-0.5">
      <div><span className="text-slate-400 w-10 inline-block">Excel</span>{show(a)}</div>
      <div><span className="text-slate-400 w-10 inline-block">API</span>{show(b)}</div>
    </div>
  );
}

/** "● Live · updated 3s ago" in the top bar; amber when nothing has come back for 30 seconds. */
export function LiveMark() {
  const now = useNow();
  if (!sync.ok && !sync.failed) return null;
  const since = sync.ok ? Math.round((now - sync.ok) / 1000) : Infinity;
  const fresh = since <= 30 && sync.ok >= sync.failed;
  return (
    <span className={`badge !py-1 border-2 border-ink ${fresh ? "bg-emerald-50 text-emerald-800" : "bg-pw-yellow text-ink"}`}
      title={sync.ok ? `Last data from the server: ${new Date(sync.ok).toLocaleTimeString()}` : "No data from the server yet"}>
      <span className={`w-2 h-2 rounded-full ${fresh ? "bg-emerald-500 animate-pulse" : "bg-ink"}`} />
      <span className="hidden xl:inline">{fresh ? `Live · updated ${dur(since)} ago` : sync.ok ? `Not updating · last ${dur(since)} ago` : "Not updating"}</span>
      <span className="xl:hidden">{fresh ? "Live" : "Paused"}</span>
    </span>
  );
}
