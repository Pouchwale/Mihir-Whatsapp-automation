import { useEffect, useState } from "react";
import { Plus, Trash2, X } from "lucide-react";
import { api } from "../api";
import {
  FACILITY_GROUPS, IDLE_MINUTES_DEFAULT, LANGS, LANG_NAME, LIMITS, triggersOf,
  type FacilityAudience, type FacilityGroup, type KeywordTrigger, type MenuTrigger, type RoutingOverview, type Triggers,
  type WorkflowDoc, type WorkflowSettings,
} from "./types";

interface Props {
  doc: WorkflowDoc;
  wfKey: string;
  /** switched on for everyone (otherwise only the test numbers reach it) */
  live: boolean;
  readOnly: boolean;
  onChange: (doc: WorkflowDoc) => void;
  onClose: () => void;
}

/** How customers reach a workflow - WATI's chatbot triggers, plus who may reach it while testing.
 *  Stored in the document's settings, so it is drafted, published and rolled back with the steps. */
export default function StartPanel({ doc, wfKey, live, readOnly, onChange, onClose }: Props) {
  const settings = doc.settings ?? {};
  const t = triggersOf(doc);
  const [routing, setRouting] = useState<RoutingOverview | null>(null);
  useEffect(() => {
    api.workflowRouting().then(setRouting).catch(() => setRouting(null));
  }, []);

  const set = (patch: Partial<WorkflowSettings>) => onChange({ ...doc, settings: { ...settings, ...patch } });
  const setTriggers = (patch: Partial<Triggers>) => set({ triggers: { ...t, ...patch } });
  const setKeyword = (i: number, patch: Partial<KeywordTrigger>) =>
    setTriggers({ keywords: t.keywords.map((k, n) => (n === i ? { ...k, ...patch } : k)) });

  const setMenu = (patch: Partial<MenuTrigger>) => setTriggers({ menu: { ...t.menu, ...patch } });
  const reachedFrom = (routing?.workflows ?? []).filter((w) => w.key !== wfKey && w.jumps_to.includes(wfKey));
  // The menu as customers see it now, with this workflow's row put where its settings say.
  const menuFor = (who: "customers" | "new") => {
    const others = (routing?.workflows ?? []).filter((w) => w.key !== wfKey && w.for_everyone && !w.main && w.menu_label
      && (w.menu_audience === who || w.menu_audience === "both"));
    const mine = t.menu.enabled && t.menu.label.en?.trim() && (t.menu.audience === who || t.menu.audience === "both")
      ? [{ label: t.menu.label.en.trim(), group: t.menu.group, me: true }] : [];
    const all = [...others.map((w) => ({ label: w.menu_label, group: w.menu_group, me: false })), ...mine];
    const rows: { title: string; items: { label: string; me: boolean }[]; me: boolean }[] =
      all.filter((e) => !e.group).map((e) => ({ title: e.label, items: [], me: e.me }));
    for (const [g, name] of Object.entries(FACILITY_GROUPS)) {
      const inside = all.filter((e) => e.group === g);
      if (inside.length === 1) rows.push({ title: inside[0].label, items: [], me: inside[0].me });
      else if (inside.length) rows.push({ title: name, items: inside, me: inside.some((e) => e.me) });
    }
    return rows;
  };

  return (
    <div className="p-4 space-y-5 text-sm">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <div className="font-semibold text-slate-900">How customers reach this workflow</div>
          <div className="text-xs text-slate-500 mt-0.5">
            Changes here go live when you publish.{" "}
            {t.main
              ? "As the main workflow it answers every message; the order-status bot only steps in if a workflow fails."
              : "The order-status bot keeps answering every message nothing here claims."}
          </div>
        </div>
        <button className="btn-ghost !h-8 !w-8 !px-0" onClick={onClose} aria-label="Close Start settings"><X className="w-4 h-4" /></button>
      </div>

      <fieldset disabled={readOnly} className="space-y-5 min-w-0">
        {/* ---- keywords ---- */}
        <section className="space-y-2">
          <div className="font-medium text-slate-800">Keywords</div>
          {t.keywords.length === 0 && <div className="text-xs text-slate-500">None yet.</div>}
          {t.keywords.map((k, i) => (
            <div key={i} className="flex gap-1.5">
              <input className="input flex-1 min-w-0" value={k.text} placeholder="e.g. sample" aria-label={`Keyword ${i + 1}`}
                onChange={(e) => setKeyword(i, { text: e.target.value })} />
              <select className="input w-32 text-xs" value={k.match} aria-label={`How keyword ${i + 1} matches`}
                onChange={(e) => setKeyword(i, { match: e.target.value as KeywordTrigger["match"] })}>
                <option value="exact">Whole message</option>
                <option value="contains">Anywhere</option>
                <option value="similar">Similar spelling</option>
              </select>
              <button className="btn-ghost !h-9 !w-9 !px-0 text-rose-600" aria-label={`Remove keyword ${i + 1}`}
                onClick={() => setTriggers({ keywords: t.keywords.filter((_, n) => n !== i) })}>
                <Trash2 className="w-4 h-4" />
              </button>
            </div>
          ))}
          <button className="btn-ghost text-xs" onClick={() => setTriggers({ keywords: [...t.keywords, { text: "", match: "exact" }] })}>
            <Plus className="w-3.5 h-3.5" /> Add a keyword
          </button>
          <div className="text-[11px] text-slate-500">
            <b>Whole message</b>: the customer sends exactly this (“sample”). <b>Anywhere</b>: it appears in what they
            write (“can I get a sample kit”). <b>Similar spelling</b>: also catches small typos (“samlpe kit”). A message with an SO, PO or item number never starts a workflow, so
            order lookups keep working.
          </div>
        </section>

        {/* ---- main menu ---- */}
        {!t.main && (
        <section className="space-y-2">
          <label className="flex items-center gap-2 font-medium text-slate-800">
            <input type="checkbox" checked={t.menu.enabled} onChange={(e) => setMenu({ enabled: e.target.checked })} />
            Show in the main menu
          </label>
          <div className="text-[11px] text-slate-500 pl-6">
            A row in the main workflow's menu (and the order-status bot's). It shows only while this workflow is
            switched on - switch it off and the row disappears.
          </div>
          {t.menu.enabled && (
            <div className="space-y-2 pl-6">
              <div className="grid grid-cols-2 gap-2">
                <label className="block">
                  <span className="text-[11px] text-slate-500">Under</span>
                  <select className="input w-full text-xs" value={t.menu.group} aria-label="Menu group"
                    onChange={(e) => setMenu({ group: e.target.value as FacilityGroup })}>
                    <option value="">Its own row at the top</option>
                    {Object.entries(FACILITY_GROUPS).map(([g, name]) => <option key={g} value={g}>{name}</option>)}
                  </select>
                </label>
                <label className="block">
                  <span className="text-[11px] text-slate-500">Who sees it</span>
                  <select className="input w-full text-xs" value={t.menu.audience} aria-label="Who sees the menu row"
                    onChange={(e) => setMenu({ audience: e.target.value as FacilityAudience })}>
                    <option value="customers">Customers only</option>
                    <option value="new">New numbers only</option>
                    <option value="both">Everyone</option>
                  </select>
                </label>
              </div>
              {LANGS.map((lg) => {
                const v = t.menu.label[lg] ?? "";
                const d = t.menu.description[lg] ?? "";
                return (
                  <div key={lg} className="space-y-1">
                    <label className="block">
                      <span className="flex justify-between text-[11px] text-slate-500">
                        <span>Row title, {LANG_NAME[lg]}{lg === "en" ? " (required)" : " (blank shows the English)"}</span>
                        <span className={v.length > LIMITS.rowTitle ? "text-rose-600 font-medium" : ""}>{v.length}/{LIMITS.rowTitle}</span>
                      </span>
                      <input className="input w-full" value={v} placeholder={lg === "en" ? "e.g. Sample kit" : ""}
                        onChange={(e) => setMenu({ label: { ...t.menu.label, [lg]: e.target.value } })} />
                    </label>
                    <label className="block">
                      <span className="flex justify-between text-[11px] text-slate-500">
                        <span>Line under it (optional)</span>
                        <span className={d.length > LIMITS.rowDesc ? "text-rose-600 font-medium" : ""}>{d.length}/{LIMITS.rowDesc}</span>
                      </span>
                      <input className="input w-full text-xs" value={d}
                        onChange={(e) => setMenu({ description: { ...t.menu.description, [lg]: e.target.value } })} />
                    </label>
                  </div>
                );
              })}
              {routing && (
                <div className="rounded-lg border border-slate-200 bg-slate-50 p-2 space-y-2">
                  <div className="text-[11px] text-slate-500">The main menu once this is switched on:</div>
                  {(["customers", "new"] as const).map((who) => {
                    const rows = menuFor(who);
                    return (
                      <div key={who}>
                        <div className="text-[11px] font-medium text-slate-600">{who === "customers" ? "Customers" : "New numbers"}</div>
                        {rows.length === 0 ? <div className="text-[11px] text-slate-400">Nothing yet</div> : (
                          <ul className="text-xs space-y-0.5">
                            {rows.map((r) => (
                              <li key={r.title}>
                                <span className={r.me && !r.items.length ? "font-semibold text-brand-800" : ""}>{r.title}</span>
                                {r.items.length > 0 && (
                                  <span className="text-slate-500"> → {r.items.map((i, n) => (
                                    <span key={i.label} className={i.me ? "font-semibold text-brand-800" : ""}>{n ? ", " : ""}{i.label}</span>
                                  ))}, Back</span>
                                )}
                              </li>
                            ))}
                          </ul>
                        )}
                      </div>
                    );
                  })}
                  <div className="text-[11px] text-slate-500">
                    A group with one facility opens it straight away; a group with several opens a short menu with a
                    Back row. Order follows the Workflows list.
                  </div>
                </div>
              )}
            </div>
          )}
        </section>
        )}

        {/* ---- the main workflow ---- */}
        <section className="space-y-1">
          <label className="flex items-center gap-2 font-medium text-slate-800">
            <input type="checkbox" checked={t.main}
              onChange={(e) => setTriggers({ main: e.target.checked })} />
            Every other message — make this the main workflow
          </label>
          <div className="text-[11px] text-slate-500 pl-6">
            Answers every message no keyword claims, from your customers and from new numbers, so the order-status
            bot stays quiet. Typing “menu”, “bye” or an order number in the middle starts it again. The bot only
            steps in if a workflow fails. Use <span className="font-mono">{"{sys.verified}"}</span> in a Condition
            step to give customers and new numbers different paths, and a Question answered by <b>The main menu:
            your live facilities</b> to offer every workflow that has <b>Show in the main menu</b> on.
          </div>
          {t.main && (routing?.workflows ?? []).some((w) => w.key !== wfKey && w.main) && (
            <div className="text-[11px] text-amber-700 pl-6">
              Another live workflow is already the main one. Only the one higher in the Workflows list answers.
            </div>
          )}
        </section>

        {/* ---- new numbers ---- */}
        <section className="space-y-1">
          <label className="flex items-center gap-2 font-medium text-slate-800">
            <input type="checkbox" checked={t.unknown_customer}
              onChange={(e) => setTriggers({ unknown_customer: e.target.checked })} />
            Numbers that are not in your customer list
          </label>
          <div className="text-[11px] text-slate-500 pl-6">
            A new contact gets this workflow instead of the “not registered” reply — once per conversation, so
            they are not greeted on every message.
          </div>
        </section>

        {/* ---- hand-offs ---- */}
        <section className="space-y-1">
          <div className="font-medium text-slate-800">From other workflows</div>
          {reachedFrom.length ? (
            <ul className="text-xs text-slate-600 list-disc pl-5">
              {reachedFrom.map((w) => <li key={w.key}>“{w.title}” hands customers over here</li>)}
            </ul>
          ) : (
            <div className="text-[11px] text-slate-500">
              No live workflow hands over here yet. Add a <b>Go to workflow</b> step in another workflow to send
              customers here, answers and all.
            </div>
          )}
        </section>

        {/* ---- who it answers ---- */}
        <section className="space-y-1">
          <div className="font-medium text-slate-800">Who it answers</div>
          <div className={`rounded-lg border px-3 py-2 text-xs ${live ? "border-emerald-200 bg-emerald-50 text-emerald-900" : "border-amber-200 bg-amber-50 text-amber-900"}`}>
            {live ? "Every customer - it is switched on." : (
              <>
                Only your test numbers until you switch it on with <b>Testing</b> in the toolbar
                {routing && (routing.test_numbers.length
                  ? <> ({routing.test_numbers.join(", ")}).</>
                  : <>. <b>No test numbers are set yet</b> - add your own phone in Settings, Conversation.</>)}
              </>
            )}
          </div>
        </section>

        {/* ---- AI ---- */}
        <section className="space-y-1">
          <label className="flex items-center gap-2 font-medium text-slate-800">
            <input type="checkbox" checked={!!settings.ai_understand}
              onChange={(e) => set({ ai_understand: e.target.checked })} />
            Understand typed answers with AI
          </label>
          <div className="text-[11px] text-slate-500 pl-6">
            When a customer types instead of tapping (“500 standup chahiye”), the AI works out which button or row they
            mean - only after the exact words and synonyms did not match. Off: they are asked again. Needs a Groq API
            key (Settings, AI assistant); only the question, its choices and what they typed are sent.
          </div>
        </section>

        {/* ---- inactivity ---- */}
        <section className="space-y-1">
          <label className="block">
            <span className="font-medium text-slate-800">End after inactivity (minutes)</span>
            <input type="number" min={1} max={1440} className="input w-28 mt-1" value={settings.idle_minutes ?? IDLE_MINUTES_DEFAULT}
              onChange={(e) => set({ idle_minutes: Number(e.target.value) })} />
          </label>
          <div className="text-[11px] text-slate-500">
            A customer who does not answer for this long is let out; their next message is answered as if they had
            just written in.
          </div>
        </section>
      </fieldset>
    </div>
  );
}
