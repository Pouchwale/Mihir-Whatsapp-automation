import { lazy, Suspense, useEffect, useRef, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation } from "react-router-dom";
import {
  Activity, BellRing, Beaker, Bot, Database, FileText, FlaskConical, GitCompareArrows, History, KeyRound,
  LayoutDashboard, LogOut, Menu, MessageSquareText, MessagesSquare, PanelLeftClose, PanelLeftOpen, Power, Rocket,
  Settings as SettingsIcon, ShieldCheck, ShoppingBag, Table2, Tags, UserCog, UserPlus, Users, Workflow, type LucideIcon,
} from "lucide-react";
import { api, auth, clearKey, getKey, onSignedOut, system, type BotState, type UserInfo, type WatiLive } from "./api";
import { ChangePassword, SignIn, StepUpHost } from "./auth";
import { confirmLeave, LiveMark } from "./ui";
import logoPink from "./assets/pouchwale-logo-pink.png";
import ActivityPage from "./pages/Activity";
import Data from "./pages/Data";
import TestData from "./pages/TestData";
import Diagnostics from "./pages/Diagnostics";
import GoLive from "./pages/GoLive";
import Imports from "./pages/Imports";
import Messages from "./pages/Messages";
import Mismatches from "./pages/Mismatches";
import NewCustomers from "./pages/NewCustomers";
import Overview from "./pages/Overview";
import People from "./pages/People";
import Sessions from "./pages/Sessions";
import Settings from "./pages/Settings";
import Simulator from "./pages/Simulator";
import SystemPage, { watiTone } from "./pages/System";
import Templates from "./pages/Templates";
import WaTemplates from "./pages/WaTemplates";
import AutoUpdates from "./pages/AutoUpdates";
import StatusNames from "./pages/StatusNames";
import WatiCredits from "./pages/WatiCredits";
import Workflows from "./pages/Workflows";
import ShopPage from "./shop/ShopPage";

// The editor pulls in the canvas library. Lazy, so it never lands in the main bundle and every other
// page loads exactly as fast as before.
const WorkflowEditor = lazy(() => import("./pages/WorkflowEditor"));

interface NavItem { to: string; label: string; icon: LucideIcon }
interface NavGroup { label?: string; items: NavItem[] }

/** Grouped the way WATI groups its own sidebar, so the layout is familiar to anyone who uses both. */
const NAV: NavGroup[] = [
  { items: [{ to: "/", label: "Overview", icon: LayoutDashboard }] },
  {
    label: "Chatbot",
    items: [
      { to: "/workflows", label: "Workflows", icon: Workflow },
      { to: "/templates", label: "Bot messages", icon: MessageSquareText },
      { to: "/status-names", label: "Order display", icon: Tags },
      { to: "/simulator", label: "Test chat", icon: FlaskConical },
    ],
  },
  { label: "Templates", items: [{ to: "/wa-templates", label: "WhatsApp templates", icon: FileText },
    { to: "/auto-updates", label: "Order auto-updates", icon: BellRing }] },
  // WATI credits (/wati-credits) is hidden for now: add { to: "/wati-credits", label: "WATI credits", icon: Wallet } back here
  {
    label: "Conversations",
    items: [
      { to: "/messages", label: "Chat log", icon: MessagesSquare },
      { to: "/sessions", label: "Live sessions", icon: Users },
    ],
  },
  { label: "Pouchwale Mini", items: [{ to: "/shop", label: "Shop messages", icon: ShoppingBag }] },
  {
    label: "Data",
    items: [
      { to: "/imports", label: "Data sources", icon: Database },
      { to: "/data", label: "Browse data", icon: Table2 },
      { to: "/test-data", label: "Test data", icon: Beaker },
      { to: "/new-customers", label: "New customers", icon: UserPlus },
      { to: "/name-mismatches", label: "Name mismatches", icon: GitCompareArrows },
    ],
  },
  {
    label: "Security",
    items: [
      { to: "/people", label: "People", icon: UserCog },
      { to: "/activity", label: "Activity log", icon: History },
      { to: "/system", label: "System", icon: ShieldCheck },
    ],
  },
  {
    label: "Setup",
    items: [
      { to: "/settings", label: "Settings", icon: SettingsIcon },
      { to: "/go-live", label: "Go live", icon: Rocket },
      { to: "/diagnostics", label: "Diagnostics", icon: Activity },
    ],
  },
];

function here(nav: NavGroup[], pathname: string) {
  const all = nav.flatMap((g) => g.items.map((i) => ({ ...i, group: g.label })));
  return all.filter((i) => (i.to === "/" ? pathname === "/" : pathname === i.to || pathname.startsWith(`${i.to}/`)))
    .sort((a, b) => b.to.length - a.to.length)[0];
}

type Mode = { mode: string; wati_mocked: boolean; orders_source: string };

/** The PouchWale wordmark - the supplied artwork, never re-typeset. Pink on white/yellow. */
function BrandMark({ className = "h-9" }: { className?: string }) {
  return <img src={logoPink} alt="PouchWale" className={`${className} w-auto shrink-0 select-none`} draggable={false} />;
}

/** Collapsed menu: the bot mark in a pink circle, since the wordmark cannot shrink to 40px legibly. */
function BotMark() {
  return (
    <div className="grid place-items-center w-10 h-10 rounded-full bg-pw-pink text-white border-2 border-ink shadow-sm shrink-0">
      <Bot className="w-5 h-5" strokeWidth={2.4} />
    </div>
  );
}

function ModePill({ mode }: { mode: Mode | null }) {
  if (!mode || mode.mode !== "dev") return null;
  return (
    <span className="badge !py-1 bg-pw-yellow text-ink border-2 border-ink" title={`Orders from: ${mode.orders_source}`}>
      <span className="w-2 h-2 rounded-full bg-ink" /> <span className="hidden xl:inline">Dev mode</span><span className="xl:hidden">Dev</span>
    </span>
  );
}

/** Live WhatsApp (WATI) status, on every page. */
function WatiBadge() {
  const [s, setS] = useState<WatiLive | null>(null);
  useEffect(() => {
    let alive = true;
    const load = () => system.wati().then((x) => alive && setS(x)).catch(() => {});
    load();
    const id = setInterval(load, 10000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  if (!s) return null;
  const t = watiTone(s.state);
  return (
    <NavLink to="/system?tab=whatsapp" title={s.reason || t.label}
      className={`badge !py-1 border-2 border-ink ${t.cls}`}>
      <span className={`w-2 h-2 rounded-full ${s.state === "up" ? "bg-emerald-500 animate-pulse" : s.state === "down" ? "bg-white" : "bg-ink"}`} />
      <span className="hidden xl:inline">{t.label}</span><span className="xl:hidden">WhatsApp</span>
    </NavLink>
  );
}

/** The two switches: the order-status bot and the Workflow bot. Changing either asks for the password
 *  and a one-time code (api.ts handles the 428). Both Offline = customers get no automatic replies. */
function BotSwitch() {
  const [s, setS] = useState<BotState | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    const load = () => system.bot().then(setS).catch(() => {});
    load();
    const id = setInterval(load, 15000);
    return () => clearInterval(id);
  }, []);
  if (!s) return null;
  const tests = s.test_numbers.length ? ` (${s.test_numbers.join(", ")})` : " (none set)";
  const flip = async (target: "bot" | "workflows") => {
    const on = (target === "bot" ? s.bot : s.workflows) === "live";
    const other = (target === "bot" ? s.workflows : s.bot) === "live";
    const next = on ? "offline" : "live";
    const name = target === "bot" ? "the Bot (order-status bot)" : "the Workflow bot";
    let msg: string;
    if (on && !other) {
      msg = `Take ${name} OFFLINE? The other one is already offline, so customers will get NO automatic replies. Test numbers still work${tests}.`;
    } else if (on && target === "bot") {
      msg = "Take the Bot OFFLINE? Only workflows will answer customers - make sure your main workflow is switched on. "
        + "Messages no workflow answers get one \"our team will reply\" note.";
    } else if (on) {
      msg = `Take the Workflow bot OFFLINE? No workflow will answer customers; the Bot answers everyone. Test numbers still get workflows${tests}.`;
    } else {
      msg = `Switch ${name} LIVE? It answers every customer again.`;
    }
    if (!confirm(msg)) return;
    setBusy(true); setErr(null);
    try { setS(await system.setBot(next, "", target)); } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const pill = (target: "bot" | "workflows", label: string) => {
    const live = (target === "bot" ? s.bot : s.workflows) === "live";
    return (
      <button onClick={() => flip(target)} disabled={busy}
        title={err || `${label}: ${live ? "online" : "offline"}${s.changed_by ? ` - last changed by ${s.changed_by}` : ""}`}
        className={`btn !h-8 ${live ? "bg-emerald-50 text-emerald-800" : "bg-pw-orange text-white"}`}>
        <Power className="w-3.5 h-3.5" /> <span className="hidden xl:inline">{label} {live ? "online" : "offline"}</span>
        <span className="xl:hidden">{target === "bot" ? "Bot" : "Flows"}</span>
      </button>
    );
  };
  return (
    <div className="flex items-center gap-2">
      {pill("bot", "Bot")}
      {pill("workflows", "Workflow bot")}
    </div>
  );
}

function Sidebar({ nav, collapsed, onToggle }: { nav: NavGroup[]; collapsed: boolean; onToggle: () => void }) {
  // On a short screen the lower groups (Security, Setup) sit below the fold: keep the open page's
  // link in view, or it hides under the Collapse bar. Only the menu scrolls, never the page.
  const navRef = useRef<HTMLElement>(null);
  const { pathname } = useLocation();
  useEffect(() => {
    const box = navRef.current;
    const link = box?.querySelector<HTMLElement>('[aria-current="page"]');
    if (!box || !link) return;
    const b = box.getBoundingClientRect(), l = link.getBoundingClientRect();
    if (l.bottom > b.bottom - 8) box.scrollTop += l.bottom - b.bottom + 24;
    else if (l.top < b.top + 8) box.scrollTop -= b.top - l.top + 24;
  }, [pathname, collapsed]);
  return (
    <aside className={`${collapsed ? "w-[72px]" : "w-64"} shrink-0 bg-pw-yellow border-r-[3px] border-ink flex flex-col transition-[width] duration-200`}>
      <div className={`h-[72px] shrink-0 flex items-center gap-3 border-b-2 border-ink ${collapsed ? "justify-center" : "px-5"}`}>
        {collapsed ? <BotMark /> : (
          <div className="min-w-0 flex items-end gap-2.5">
            <BrandMark className="h-10" />
            <div className="pb-0.5 text-[10.5px] font-extrabold uppercase tracking-[0.06em] text-ink leading-tight">Order<br />Status Bot</div>
          </div>
        )}
      </div>
      <nav ref={navRef} className="flex-1 overflow-y-auto py-4 px-3 space-y-5">
        {nav.map((g, gi) => (
          <div key={gi}>
            {g.label && !collapsed && <div className="px-3 mb-1.5 text-[10.5px] font-extrabold uppercase tracking-[0.08em] text-ink/70">{g.label}</div>}
            {g.label && collapsed && <div className="mx-3 mb-2 border-t-2 border-ink/20" />}
            <div className="space-y-1">
              {g.items.map(({ to, label, icon: Icon }) => (
                <NavLink key={to} to={to} end={to === "/"} title={collapsed ? label : undefined}
                  className={({ isActive }) =>
                    `flex items-center gap-3 rounded-full text-sm border-2 transition-[background-color,box-shadow] duration-150 ${collapsed ? "justify-center h-10" : "px-3 h-9"} ${
                      isActive ? "bg-white border-ink shadow-sm font-extrabold text-ink" : "border-transparent font-bold text-ink hover:bg-pw-yellow-shade"}`}>
                  {({ isActive }) => (
                    <>
                      <Icon className={`w-[18px] h-[18px] shrink-0 ${isActive ? "text-pw-pink" : "text-ink"}`} strokeWidth={2.4} />
                      {!collapsed && <span className="truncate">{label}</span>}
                    </>
                  )}
                </NavLink>
              ))}
            </div>
          </div>
        ))}
      </nav>
      <button onClick={onToggle} title={collapsed ? "Expand the menu" : "Collapse the menu"}
        className="h-12 shrink-0 flex items-center justify-center gap-2 border-t-2 border-ink text-[11px] font-extrabold uppercase tracking-[0.06em] text-ink hover:bg-pw-yellow-shade">
        {collapsed ? <PanelLeftOpen className="w-4 h-4" /> : <><PanelLeftClose className="w-4 h-4" /> Collapse</>}
      </button>
    </aside>
  );
}

export default function App() {
  const [user, setUser] = useState<UserInfo | null | undefined>(undefined);
  const [mode, setMode] = useState<Mode | null>(null);
  const [pw, setPw] = useState(false);
  const [version, setVersion] = useState("");
  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem("sidebar_collapsed") === "1"; } catch { return false; }
  });
  const { pathname } = useLocation();
  const editor = pathname.startsWith("/workflows/");
  const [drawer, setDrawer] = useState(false);
  useEffect(() => setDrawer(false), [pathname]);

  useEffect(() => {
    onSignedOut(() => setUser(null));
    if (!getKey()) { setUser(null); return; }
    auth.me().then((m) => setUser(m.user)).catch(() => { clearKey(); setUser(null); });
    return () => onSignedOut(null);
  }, []);
  const isAdmin = !!user; // only owners and admins can sign in; employees work in WATI
  useEffect(() => {
    if (!isAdmin) return;
    api.overview().then((o) => setMode(o.health)).catch(() => {});
    system.version().then((v) => setVersion(v.version)).catch(() => {});
  }, [isAdmin]);

  const toggle = () => setCollapsed((c) => {
    try { localStorage.setItem("sidebar_collapsed", c ? "0" : "1"); } catch { /* private mode */ }
    return !c;
  });
  const signOut = async () => {
    if (!confirmLeave()) return;
    try { await auth.logout(); } catch { /* already gone */ }
    clearKey();
    setUser(null);
  };

  if (user === undefined) return <div className="p-8 text-slate-600">Loading…</div>;
  if (user === null) return <SignIn onIn={(u) => setUser(u)} />;

  const nav = NAV;
  const current = here(nav, pathname);
  const routes = (
    <Routes>
      <Route path="/" element={<Overview />} />
      <Route path="/workflows" element={<Workflows />} />
      <Route path="/workflows/:key" element={
        <Suspense fallback={<div className="p-8 text-slate-600">Loading the editor…</div>}>
          <WorkflowEditor />
        </Suspense>} />
      <Route path="/templates" element={<Templates />} />
      <Route path="/status-names" element={<StatusNames />} />
      <Route path="/simulator" element={<Simulator />} />
      <Route path="/wa-templates" element={<WaTemplates />} />
      <Route path="/auto-updates" element={<AutoUpdates />} />
      <Route path="/wati-credits" element={<WatiCredits />} />
      <Route path="/messages" element={<Messages />} />
      <Route path="/sessions" element={<Sessions />} />
      <Route path="/shop" element={<ShopPage />} />
      <Route path="/imports" element={<Imports />} />
      <Route path="/data" element={<Data />} />
      <Route path="/test-data" element={<TestData />} />
      <Route path="/new-customers" element={<NewCustomers />} />
      <Route path="/name-mismatches" element={<Mismatches />} />
      <Route path="/people" element={<People me={user} />} />
      <Route path="/activity" element={<ActivityPage />} />
      <Route path="/system" element={<SystemPage />} />
      <Route path="/settings" element={<Settings />} />
      <Route path="/go-live" element={<GoLive />} />
      <Route path="/diagnostics" element={<Diagnostics />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );

  return (
    <div className="h-full flex">
      <StepUpHost />
      {(pw || user.must_change_password) && (
        <ChangePassword forced={user.must_change_password} onClose={() => setPw(false)}
          onDone={(s) => { setUser(s.user); setPw(false); }} />
      )}
      <div className={editor ? "flex" : "hidden lg:flex"}>
        <Sidebar nav={nav} collapsed={collapsed || editor} onToggle={toggle} />
      </div>
      {drawer && !editor && (
        // below 1024px the menu is a drawer, so the page keeps the whole width
        <div className="lg:hidden fixed inset-0 z-40 flex" role="dialog" aria-modal="true" aria-label="Menu">
          <div className="absolute inset-0 bg-ink/40" onClick={() => setDrawer(false)} />
          <div className="relative z-10 flex h-full shadow-xl">
            <Sidebar nav={nav} collapsed={false} onToggle={() => setDrawer(false)} />
          </div>
        </div>
      )}
      <div className="flex-1 min-w-0 flex flex-col">
        {!editor && (
          <header className="h-[64px] lg:h-[72px] shrink-0 bg-white border-b-2 border-ink flex items-center gap-2 lg:gap-3 px-3 lg:px-6">
            <button className="lg:hidden btn-ghost !px-2.5" aria-label="Open the menu" onClick={() => setDrawer(true)}><Menu className="w-5 h-5" /></button>
            <div className="hidden sm:block min-w-0 truncate text-[12px] font-extrabold uppercase tracking-[0.06em]">
              {current?.group && <span className="text-pw-pink-shade">{current.group}<span className="mx-2 text-ink/40">|</span></span>}
              <span className="text-ink">{current?.label ?? ""}</span>
            </div>
            <div className="ml-auto flex items-center gap-1.5 lg:gap-2.5 min-w-0">
              <span className="hidden sm:contents">
                <LiveMark />
                <ModePill mode={mode} />
                {isAdmin && <WatiBadge />}
              </span>
              {isAdmin && <BotSwitch />}
              <div className="hidden 2xl:block text-right leading-tight pl-1">
                <div className="text-sm font-extrabold">{user.name}</div>
                <div className="text-[10.5px] font-bold uppercase tracking-[0.06em] text-slate-600">{user.role}</div>
              </div>
              {user.id !== null && <button className="hidden sm:inline-flex btn-ghost !px-3" title="Change password" onClick={() => setPw(true)}><KeyRound className="w-4 h-4" /></button>}
              <button className="btn-ghost !px-3 xl:!px-4" onClick={signOut} title="Sign out" aria-label="Sign out"><LogOut className="w-4 h-4" /><span className="hidden xl:inline">Sign out</span></button>
            </div>
          </header>
        )}
        <main className={`flex-1 min-h-0 ${editor ? "overflow-hidden" : "overflow-y-auto"}`}>
          {editor ? routes : (
            <div className="max-w-7xl mx-auto px-3 sm:px-6 py-4 sm:py-6 space-y-5">
              {routes}
              {version && <div className="pt-6 text-[11px] font-bold uppercase tracking-[0.06em] text-slate-500">PouchWale order bot | v{version}</div>}
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
