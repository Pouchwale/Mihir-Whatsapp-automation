// The signed-in session. Kept in sessionStorage: closing the tab signs you out of this tab.
const KEY_STORAGE = "session_token";
const DEVICE_STORAGE = "device_id";

export function getKey(): string {
  try {
    return sessionStorage.getItem(KEY_STORAGE) || "";
  } catch {
    return "";
  }
}
export function setKey(k: string) {
  try {
    sessionStorage.setItem(KEY_STORAGE, k);
  } catch {}
}
export function clearKey() {
  try {
    sessionStorage.removeItem(KEY_STORAGE);
  } catch {}
}
/** A random id for this browser, so a sign-in from a new device can be reported. */
export function deviceId(): string {
  try {
    let id = localStorage.getItem(DEVICE_STORAGE);
    if (!id) {
      id = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
      localStorage.setItem(DEVICE_STORAGE, id);
    }
    return id;
  } catch {
    return "";
  }
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, msg: string) {
    super(msg);
    this.status = status;
  }
}

/** Called when a dangerous action needs the password and a one-time code: resolves to an approval
 *  token, or rejects if the person cancels. Registered by the StepUp dialog in App. */
type StepupHandler = (action: string, message: string) => Promise<string>;
let stepupHandler: StepupHandler | null = null;
export function onStepup(h: StepupHandler | null) {
  stepupHandler = h;
}
/** Called when the session has ended (signed out elsewhere, idle too long). */
let signedOut: (() => void) | null = null;
export function onSignedOut(h: (() => void) | null) {
  signedOut = h;
}

function authHeaders(): Record<string, string> {
  const t = getKey();
  return t ? { Authorization: `Bearer ${t}`, "X-Device-Id": deviceId() } : {};
}

async function raw(url: string, init: RequestInit = {}): Promise<Response> {
  const headers: Record<string, string> = { ...authHeaders(), ...(init.headers as Record<string, string> | undefined) };
  if (init.body && !(init.body instanceof FormData)) headers["Content-Type"] = "application/json";
  let r = await fetch(url, { ...init, headers });
  if (r.status === 428 && stepupHandler) {
    let detail: { stepup?: string; message?: string } = {};
    try { detail = (await r.clone().json()).detail || {}; } catch {}
    if (detail.stepup) {
      const token = await stepupHandler(detail.stepup, detail.message || "");
      r = await fetch(url, { ...init, headers: { ...headers, "X-Stepup-Token": token } });
    }
  }
  if (r.status === 401 && getKey() && !url.includes("/auth/")) {
    clearKey();
    signedOut?.();
  }
  return r;
}

async function at<T>(base: string, path: string, init: RequestInit = {}): Promise<T> {
  const r = await raw(`${base}${path}`, init);
  if (!r.ok) {
    let detail: unknown = r.statusText;
    try {
      detail = (await r.json()).detail || detail;
    } catch {}
    const msg = typeof detail === "string" ? detail : (detail as { message?: string })?.message || JSON.stringify(detail);
    throw new ApiError(r.status, msg);
  }
  return (await r.json()) as T;
}

export async function req<T>(path: string, init: RequestInit = {}): Promise<T> {
  return at<T>("/admin/api", path, init);
}

/** A file the browser should save (exports). */
async function download(path: string, filename: string) {
  const r = await raw(`/admin/api${path}`);
  if (!r.ok) throw new ApiError(r.status, r.statusText);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const api = {
  overview: () => req<Overview>("/overview"),
  /** Who wrote in, who answered them, and the conversation list - one range, one set of filters. */
  insights: (f: InsightFilters) => req<Insights>("/insights" + query(f)),
  /** The same list the page shows, as a spreadsheet the browser saves. */
  insightsCsv: async (f: InsightFilters) => {
    const r = await raw(`/admin/api/insights.csv${query({ ...f, limit: undefined, offset: undefined })}`);
    if (!r.ok) throw new ApiError(r.status, r.statusText);
    return r.blob();
  },
  sessions: () => req<SessionRow[]>("/sessions"),
  session: (phone: string) => req<SessionDetail>(`/sessions/${phone}`),
  resetSession: (phone: string) => req<{ ok: boolean }>(`/sessions/${phone}/reset`, { method: "POST" }),
  // your team's own reply, sent to the customer on WhatsApp - only while a person has the chat
  sessionReply: (phone: string, text: string) =>
    req<{ ok: boolean }>(`/sessions/${phone}/reply`, { method: "POST", body: JSON.stringify({ text }) }),
  messages: (p: Record<string, string | number>) => req<Paged<Msg>>(`/messages?${qs(p)}`),
  mismatches: () => req<Mismatch[]>("/mismatches"),
  imports: (kind?: string) => req<SyncRun[]>(`/imports${kind ? `?kind=${kind}` : ""}`),
  importCustomers: (file?: File) => {
    const fd = new FormData();
    if (file) fd.append("file", file);
    return req<SyncRun>("/import-customers", { method: "POST", body: file ? fd : undefined });
  },
  refreshOrders: () => req<SyncRun>("/refresh-orders", { method: "POST" }),
  testFetch: () => req<Preview>("/test-fetch", { method: "POST" }),
  ordersSource: () => req<OrdersSource>("/orders-source"),
  customers: (q = "") => req<CustomerRow[]>(`/customers?q=${encodeURIComponent(q)}`),
  orders: (q = "") => req<OrderRow[]>(`/orders?q=${encodeURIComponent(q)}`),
  outbox: () => req<Outbound[]>("/outbox"),
  queue: () => req<QueueRow[]>("/queue"),
  simulate: (phone: string, text: string, type: "text" | "audio" = "text", selection?: Selection) =>
    req<SimResult>("/simulate", { method: "POST", body: JSON.stringify({ phone, text, type, selection }) }),
  // go-live readiness
  readiness: (deep = true) => req<Readiness>(`/readiness?deep=${deep}`),
  // --- Meta-approved WhatsApp templates (made and approved in WATI; here they are only used) ---
  waTemplates: (refresh = false) => req<WaCatalogue>(`/wa-templates${refresh ? "?refresh=true" : ""}`),
  waApproved: (refresh = false) => req<WaCatalogue>(`/wa-templates/approved${refresh ? "?refresh=true" : ""}`),
  waSend: (phone: string, t: WaSendIn, order_id?: number | null) =>
    req<{ ok: boolean; detail: string }>("/wa-templates/send", { method: "POST", body: JSON.stringify({ ...t, phone, order_id: order_id ?? null }) }),
  waFields: () => req<WaFields>("/wa-templates/fields"),
  waCustomerOrders: (phone: string) =>
    req<{ customer: { phone: string; name: string; code: string } | null; orders: WaOrderLine[] }>(`/wa-templates/orders?phone=${encodeURIComponent(phone)}`),
  waOrders: (q: string) => req<{ orders: WaOrderLine[]; total: number }>(`/wa-templates/orders?q=${encodeURIComponent(q)}`),
  waRecipients: () => req<{ phone: string; name: string; code: string }[]>("/wa-templates/recipients"),
  waBroadcast: (t: WaSendIn, phones: string[], orders: number[] = []) =>
    req<{ ok: boolean; id: number }>("/wa-templates/broadcasts", { method: "POST", body: JSON.stringify({ ...t, phones, orders }) }),
  waBroadcasts: () => req<WaBroadcast[]>("/wa-templates/broadcasts"),
  waBroadcastDetail: (id: number) => req<WaBroadcast>(`/wa-templates/broadcasts/${id}`),
  waBroadcastStop: (id: number) => req<{ ok: boolean }>(`/wa-templates/broadcasts/${id}/stop`, { method: "POST" }),

  // --- visual workflow builder ---
  workflows: () => req<WorkflowSummary[]>("/workflows"),
  workflowExamples: () => req<{ key: string; title: string; description: string; steps: number }[]>("/workflows/examples"),
  workflow: (key: string) => req<WorkflowDetail>(`/workflows/${key}`),
  workflowCreate: (title: string, from_example = "") =>
    req<WorkflowDetail>("/workflows", { method: "POST", body: JSON.stringify({ title, from_example }) }),
  workflowRename: (key: string, title: string) =>
    req<{ ok: boolean }>(`/workflows/${key}`, { method: "PATCH", body: JSON.stringify({ title }) }),
  workflowDelete: (key: string) => req<{ ok: boolean }>(`/workflows/${key}`, { method: "DELETE" }),
  workflowSaveDraft: (key: string, doc: WorkflowDoc, base_version?: number) =>
    req<{ ok: boolean; version: number; saved_at: string; issues: WfIssue[] }>(
      `/workflows/${key}/draft`, { method: "PUT", body: JSON.stringify({ doc, base_version }) }),
  workflowValidate: (doc: WorkflowDoc, key = "") =>
    req<{ ok: boolean; issues: WfIssue[] }>("/workflows/validate", { method: "POST", body: JSON.stringify({ doc, key }) }),
  workflowPublish: (key: string, version?: number, notes = "") =>
    req<{ ok: boolean; published_version: number; issues: WfIssue[] }>(
      `/workflows/${key}/publish`, { method: "POST", body: JSON.stringify({ version, notes }) }),
  workflowUnpublish: (key: string) => req<{ ok: boolean }>(`/workflows/${key}/unpublish`, { method: "POST" }),
  workflowVersions: (key: string) => req<WfVersion[]>(`/workflows/${key}/versions`),
  workflowVersion: (key: string, version: number) =>
    req<{ version: number; doc: WorkflowDoc }>(`/workflows/${key}/versions/${version}`),
  workflowSimulate: (key: string, body: {
    text?: string; state?: Record<string, unknown>; language?: string; use?: string; contact_name?: string;
    /** test as this customer, so data checks use their real orders */
    phone?: string;
    /** a picture, document or location sent instead of text */
    media?: { type: string; url: string; address?: string };
  }) =>
    req<SimTurn>(`/workflows/${key}/simulate`, { method: "POST", body: JSON.stringify(body) }),
  // a WATI chatbot export, or a file exported from here; always lands as a new draft
  workflowImport: (data: unknown, title = "") =>
    req<WorkflowDetail & { report: import("./workflow/types").ImportReport }>(
      "/workflows/import", { method: "POST", body: JSON.stringify({ data, title }) }),
  workflowExport: (key: string, use: "draft" | "published" = "draft") =>
    req<Record<string, unknown>>(`/workflows/${key}/export?use=${use}`),
  workflowDuplicate: (key: string) => req<WorkflowDetail>(`/workflows/${key}/duplicate`, { method: "POST" }),
  // what a Find-in-your-data step can look at, under the owner's own column names
  dataFields: () => req<DataFieldsInfo>("/workflows/data-fields"),
  // the owner's own saved questions
  questionPresets: () => req<import("./workflow/types").SavedQuestion[]>("/workflows/question-presets"),
  saveQuestionPreset: (label: string, spec: Record<string, unknown>) =>
    req<import("./workflow/types").SavedQuestion>("/workflows/question-presets", { method: "POST", body: JSON.stringify({ label, spec }) }),
  deleteQuestionPreset: (id: number) => req<{ ok: boolean }>(`/workflows/question-presets/${id}`, { method: "DELETE" }),
  // English into Hindi and Gujarati: the AI when a Groq key is set (Settings), else the free translators
  workflowTranslate: (texts: string[], targets: ("hi" | "gu")[] = ["hi", "gu"]) =>
    req<{ translations: Partial<Record<"hi" | "gu", string[]>> }>(
      "/workflows/translate", { method: "POST", body: JSON.stringify({ texts, targets }) }),
  // --- workflows answering customers ---
  workflowSetLive: (key: string, live: boolean) =>
    req<{ ok: boolean; live: boolean }>(`/workflows/${key}/live`, { method: "POST", body: JSON.stringify({ live }) }),
  workflowReorder: (keys: string[]) =>
    req<{ ok: boolean }>("/workflows/reorder", { method: "POST", body: JSON.stringify({ keys }) }),
  workflowRouting: () => req<RoutingOverview>("/workflows/routing"),
  workflowRuns: () => req<WorkflowRunInfo[]>("/workflows/runs"),
  workflowStats: (days: number) => req<WorkflowStats>(`/workflows/stats?days=${days}`),
  workflowEndRun: (phone: string) => req<{ ok: boolean }>(`/workflows/runs/${phone}`, { method: "DELETE" }),
  // --- a person has the chat: the bot is quiet ---
  handovers: () => req<HandoverInfo[]>("/handovers"),
  /** Give the chat to somebody. `member_id` names one of your team (and assigns them in WATI too);
   *  a bare `assignee` is a name typed for someone who is not on the list. Assigning a chat that a
   *  person already has passes it on without restarting the customer's wait. */
  handToPerson: (phone: string, opts: { member_id?: number | null; assignee?: string; notify_wati?: boolean } = {}) =>
    req<AssignResult>(`/handovers/${phone}`, { method: "POST", body: JSON.stringify(opts) }),
  handBack: (phone: string) => req<{ ok: boolean }>(`/handovers/${phone}`, { method: "DELETE" }),
  // --- your team: who a chat can be given to ---
  team: () => req<TeamMember[]>("/team"),
  saveTeamMember: (id: number | null, body: TeamMemberIn) =>
    req<TeamMember>(id ? `/team/${id}` : "/team", { method: id ? "PUT" : "POST", body: JSON.stringify(body) }),
  deleteTeamMember: (id: number) => req<{ ok: boolean }>(`/team/${id}`, { method: "DELETE" }),
  // --- numbers that signed up through a workflow ---
  newCustomers: () => req<NewCustomerRow[]>("/new-customers"),
  newNumbers: () => req<NewNumbers>("/new-customers/all"),
  deleteNewCustomer: (phone: string) => req<{ ok: boolean }>(`/new-customers/${phone}`, { method: "DELETE" }),
  // --- the AI assistant (Groq): builds run as jobs the editor polls ---
  aiStatus: () => req<AiStatus>("/workflows/ai/status"),
  aiBuild: (key: string, instruction: string, doc: WorkflowDoc | null, history: string[] = []) =>
    req<AiJob>(`/workflows/${key}/ai/build`, { method: "POST", body: JSON.stringify({ instruction, doc, history }) }),
  aiCreate: (instruction: string) =>
    req<AiJob>("/workflows/ai/create", { method: "POST", body: JSON.stringify({ instruction }) }),
  aiJob: (id: string) => req<AiJob>(`/workflows/ai/jobs/${id}`),
  aiReview: (key: string, doc: WorkflowDoc) =>
    req<AiReview>(`/workflows/${key}/ai/review`, { method: "POST", body: JSON.stringify({ doc }) }),

  diagnostics: () => req<Diagnostics>("/diagnostics"),
  webhookSelfTest: () => req<{ ok: boolean; url: string; status?: number; detail: string }>("/wati/self-test", { method: "POST" }),
  watiWebhooks: () => req<{ ok: boolean; detail?: string; webhooks: Record<string, unknown>[] }>("/wati/webhooks"),
  // data connections
  connections: () => req<Connections>("/connections"),
  saveConnections: (values: Record<string, unknown>) => req<{ ok: boolean; errors: Record<string, string>; fields?: Record<string, ConnField> }>("/connections", { method: "PUT", body: JSON.stringify({ values }) }),
  resetConnections: (keys: string[]) => req<{ ok: boolean; fields: Record<string, ConnField> }>("/connections/reset", { method: "POST", body: JSON.stringify({ keys }) }),
  testOrders: (values: Record<string, unknown>) => req<Preview>("/connections/orders/test", { method: "POST", body: JSON.stringify({ values }) }),
  testCustomers: (values: Record<string, unknown>) => req<CustomerTest>("/connections/customers/test", { method: "POST", body: JSON.stringify({ values }) }),
  // template editor
  templates: () => req<Catalog>("/templates"),
  templatePreview: (p: { kind: string; key: string; lang: string; text: string }) => req<{ errors: string[]; rendered: string }>("/templates/preview", { method: "POST", body: JSON.stringify(p) }),
  templateSave: (kind: string, key: string, texts: Record<string, string>) => req<{ ok: boolean; errors: Record<string, string[]> }>(`/templates/${kind}/${key}`, { method: "PUT", body: JSON.stringify({ texts }) }),
  templateReset: (kind: string, key: string) => req<{ ok: boolean }>(`/templates/${kind}/${key}`, { method: "DELETE" }),
  templateHistory: (kind: string, key: string) => req<{ id: number; lang: string; text: string | null; action: string; changed_at: string }[]>(`/templates/${kind}/${key}/history`),
  templateButtons: (key: string, buttons: string[]) => req<{ ok: boolean; errors: string[]; buttons: string[] }>(`/templates/buttons/${key}`, { method: "PUT", body: JSON.stringify({ buttons }) }),
  templateTestSend: (p: { kind: string; key: string; lang: string; phone: string; text?: string }) => req<TestSendResult>("/templates/test-send", { method: "POST", body: JSON.stringify(p) }),
  watiStatus: () => req<WatiStatus>("/templates/wati-status"),
  customSave: (c: CustomReply) => req<{ ok: boolean; errors: string[] }>("/templates/custom", { method: "POST", body: JSON.stringify(c) }),
  customTest: (text: string) => req<{ match: CustomReply | null }>("/templates/custom/test", { method: "POST", body: JSON.stringify({ text }) }),
};

export interface Diagnostics {
  verdict: string; wati_mocked: boolean;
  inbound: { at: string; client_ip: string | null; status: number; outcome: string; reason: string | null; phone: string | null; event_type: string | null; wati_msg_id: string | null }[];
  outbound: { at: string; phone: string; kind: string; sent: boolean | null; error: string | null; text: string; simulated: boolean }[];
  failed_queue: { at: string; phone: string; status: string; attempts: number; error: string | null }[];
  alerts: { title: string; detail: string; level: string; at: string }[];
}

export type CheckStatus = "pass" | "warn" | "fail";
export interface Check { key: string; title: string; status: CheckStatus; detail: string; fix: string; where: string; group: string }
export interface Readiness {
  ready: boolean; mode: string; deep: boolean; checked_at: string;
  counts: { pass: number; warn: number; fail: number }; checks: Check[];
}
export interface ConnField { value: unknown; is_set: boolean | null; secret: boolean; from_db: boolean; choices: string[]; type: string }
/** Where a copy of each import is kept, and whether that folder works. */
export interface BackupInfo {
  dir: string; on: boolean; writable: boolean; error: string;
  keep?: number; files?: { name: string; kind: string; size: number; at: string }[];
}
export interface Connections {
  fields: Record<string, ConnField>; column_fields: string[]; required_columns: string[]; customers_source_effective: string;
  backup: BackupInfo;
  last_orders_preview: Preview | null; jobs: { id: string; next_run: string | null; trigger: string }[]; env_note: string;
}
export interface CustomerTest {
  ok: boolean; source: string; error: string | null; headers: string[]; warnings?: string[]; backup?: BackupInfo;
  accepted: number; rejected: number; rejected_rows: Record<string, string | number | null>[];
  sample: { phone: string; code: string | null; name: string; raw_contact: string | null; extra?: Record<string, string> }[];
}

export interface WaTemplateButton { type: string; text: string; url?: string; phone?: string }
export interface WaTemplate {
  id: string; name: string; status: string; quality: string; category: string;
  language: string; body: string; footer: string; last_modified: string; feedback: string;
  header: { type: string; text: string; link: string } | null;
  buttons: WaTemplateButton[];
  /** the {{...}} values to fill in on every send, in reading order */
  variables: string[];
  /** WATI's own name for a numbered value, e.g. {"1": "name", "2": "ItemCode"} */
  labels?: Record<string, string>;
}
export interface WaField { key: string; label: string }
export interface WaFields { customer: WaField[]; order: WaField[] }
export interface WaOrderLine {
  id: number; so_no: string; po_no: string; fg_item_code: string; fg_description: string; real_status: string;
  customer_name: string; is_test: boolean; numbers?: number;
}
export interface WaCatalogue { ok: boolean; simulated?: boolean; detail?: string; templates: WaTemplate[]; waba_id_set?: boolean }
export interface WaSendIn { name: string; language?: string; params: Record<string, string> }
export interface WaBroadcastResult { phone: string; name: string; state: "sent" | "failed" | "skipped"; error: string; so_no?: string }
export interface WaBroadcast {
  id: number; template: string; language: string; status: "running" | "done" | "stopped" | "interrupted";
  total: number; sent: number; failed: number; skipped: number; created_by: string | null;
  params: Record<string, string>; created_at: string | null; finished_at: string | null;
  results?: WaBroadcastResult[];
}

export type Lang = "en" | "hi" | "gu";

// The workflow document model lives with the editor that owns it; api.ts only carries it.
import type {
  AiJob, AiReview, AiStatus, DataFieldsInfo, HandoverInfo, NewCustomerRow, RoutingOverview, SimTurn, TeamMember,
  WfIssue, WfVersion, WorkflowDetail, WorkflowDoc, WorkflowRunInfo, WorkflowSummary,
} from "./workflow/types";
export type {
  HandoverInfo, NewCustomerRow, RoutingOverview, SimTurn, TeamMember, WfIssue, WfVersion, WorkflowDetail,
  WorkflowDoc, WorkflowRunInfo, WorkflowSummary,
};

/** Every number not in the customer list that wrote in (the New customers page). */
export type NewNumberStatus = "wrote_only" | "signed_up" | "customer_now";
export interface NewNumberRow {
  phone: string;
  status: NewNumberStatus;
  name: string;
  whatsapp_name: string;
  details: Record<string, string>;
  signup_workflow: string;
  workflows: string[];
  first_at: string | null;
  last_at: string | null;
  signed_up_at: string | null;
  messages_in: number;
  last_text: string;
  is_test: boolean;
}
export interface NewNumbers { rows: NewNumberRow[]; workflows: { key: string; title: string }[] }

/** What one member's form sends; everything is optional except the name. */
export interface TeamMemberIn { name: string; wati_email?: string; wati_team?: string; note?: string; active?: boolean }
/** `wati_error` is WATI's own sentence when the chat could not be assigned there - the assignment
 *  on this site still stands. `passed_on` means somebody already had the chat. */
export interface AssignResult { ok: boolean; assignee: string; passed_on: boolean; wati_error: string }
export interface LangText { default: string; text: string; overridden: boolean }
export interface CatalogTemplate {
  key: string; title: string; when: string; allowed: string[]; required: string[]; max_len: number; trilingual: boolean; neutral: boolean; menu: string;
  langs: Record<Lang, LangText>; buttons: string[]; buttons_editable: boolean; buttons_default: string[]; buttons_overridden: boolean; in_flow: boolean;
}
export interface FlowNode { key: string; kind: "customer" | "bot"; title: string; when?: string; text?: string; col: number; row: number }
export interface FlowEdge { from: string; to: string; label: string }
export interface WatiStatus { connected: boolean; mocked: boolean; detail: string; base_url: string; api_version: string }
export interface TestSendResult { ok: boolean; mocked?: boolean; sent_to?: string; text?: string; options?: MenuOptions | null; detail: string }
export interface CatalogLabel { key: string; title: string; when: string; max_len: number; placeholders: string[]; intent: string | null; langs: Record<Lang, LangText> }
export interface CustomReply { key: string; title: string; triggers: string[]; texts: Record<string, string>; buttons: string[]; enabled: boolean }
export interface Catalog {
  templates: CatalogTemplate[]; labels: CatalogLabel[]; custom: CustomReply[]; sample: Record<string, string | number>;
  languages: Record<Lang, string>; button_choices: { key: string; label: string }[]; loaded_at: string | null;
  placeholder_labels: Record<string, string>;
  so_menu_style: "auto" | "list";
  flow: { nodes: FlowNode[]; edges: FlowEdge[] };
}

/** Only the filters that are actually set reach the server, so the URL stays readable in the network
 *  tab and an empty box never means "match the empty string". */
function query(f: InsightFilters): string {
  const q = new URLSearchParams();
  Object.entries(f).forEach(([k, v]) => {
    if (v !== undefined && v !== "" && v !== null) q.set(k, String(v));
  });
  const text = q.toString();
  return text ? `?${text}` : "";
}

function qs(p: Record<string, string | number>) {
  return Object.entries(p)
    .filter(([, v]) => v !== "" && v !== undefined && v !== null)
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
    .join("&");
}

// ---- types ----
export interface Health {
  status: string; db: boolean; mode: string; wati_mocked: boolean; orders_source: string;
  last_customer_sync: string | null; last_order_refresh: string | null; orders_fetched_at: string | null; orders_stale: boolean; time: string;
}
export interface Overview {
  health: Health;
  counts: { customers: number; orders: number; distinct_so: number; active_sessions: number; mismatches: number; queued: number; failed_queue: number };
  messages_per_day: { date: string; in: number; out: number }[];
  outcomes: { outcome: string; count: number }[];
  last_runs: { customers: SyncRun | null; orders: SyncRun | null };
  orders_by_source?: { name: string; test: boolean; rows: number; so: number }[];
  jobs: { id: string; next_run: string | null; trigger: string }[];
  alerts: { title: string; detail: string; level: string; at: string }[];
  config: Record<string, string | number | boolean>;
}
export interface SessionRow {
  phone: string; step: string; so_no: string | null; po_no: string | null; fg_code: string | null; pending_value: string | null;
  pending_kind: string | null; attempts: number; language: string; lang_chosen?: boolean; updated_at: string | null; customer_name?: string | null;
}
export interface OptionItem { title: string; description: string }
export interface MenuOptions { kind: "buttons" | "list"; items: OptionItem[]; button_text: string; section_title: string; header: string; footer: string }
export interface Selection { kind: "buttons" | "list"; title: string; description?: string }
export interface Msg {
  id: number; wati_msg_id: string | null; phone: string; direction: "in" | "out"; type: string; text: string | null;
  transcript: string | null; outcome: string | null; step_after: string | null; created_at: string | null; options?: MenuOptions | null;
}
export interface SessionDetail { session: SessionRow | null; customer: { name: string; code: string | null } | null; messages: Msg[] }
export interface Paged<T> { total: number; page: number; page_size: number; items: T[] }
export interface Mismatch { id: number; phone: string; excel_name: string; api_name: string; so_no: string | null; created_at: string }
export interface SyncRun {
  id: number; kind: string; source: string | null; started_at: string; finished_at: string | null; ok: boolean; total_rows: number;
  accepted: number; rejected: number; rejected_rows: Record<string, string | number | null>[]; raw_headers: string[]; warnings: string[]; error: string | null;
  sources?: SourceCount[];
}
/** One source URL in an order refresh: rows fetched, left out by the row filter, skipped, kept. */
export interface SourceCount { name: string; url: string; fetched: number; left_out: number; skipped: number; older_copy?: number; not_shared?: number; kind?: string; kept: number; so: number }
export interface Preview {
  ok: boolean; source: string; headers: string[]; resolved: Record<string, string>; warnings: string[]; missing: string[];
  total_raw: number; mapped: number; sample: Record<string, string | null>[]; error: string | null; at: string;
  /** rows the import would leave out, and why */
  skipped: number; skipped_rows: Record<string, string | number | null>[];
  backup?: BackupInfo;
  /** the "only keep rows where…" rule as it ran */
  row_filter?: RowFilterResult;
  /** per column with few different values: its parts (Front, Back…) and whole values, with row counts */
  column_choices?: Record<string, { parts: { value: string; rows: number }[]; values: { value: string; rows: number }[] }>;
}
export interface RowFilterResult {
  on: boolean; column: string; wanted: string[]; mode: string; keep_blank: boolean; kept_blank: number;
  kept: number; left_out: number;
  left_out_by_value: Record<string, number>; note: string; error: string | null;
}
export interface OrdersSource {
  source: string; format: string; file_path: string | null; api_url: string; api_method: string; api_key_in: string; api_key_name: string;
  api_key_set: boolean; sql_url_set: boolean; column_map: Record<string, string>; last_preview: Preview | null;
}
export interface CustomerRow {
  phone: string; code: string | null; name: string; raw_contact: string | null; imported_at: string | null; so_numbers: string[];
  /** the SO numbers their own rows in the SAP export carried, when it has an SO column */
  listed_so: string[];
  /** the owner's own heading for that column, e.g. "SO No" */
  so_label: string;
  /** your own columns, under the names you gave them */
  extra: Record<string, string>;
  /** added on the Test data page */
  is_test?: boolean;
}
export interface OrderRow {
  id: number; so_no: string; po_no: string | null; fg_item_code: string | null; fg_description: string | null;
  customer_name: string; customer_code: string | null; connection_status: string | null; real_status: string | null; fetched_at: string;
  extra: Record<string, string>;
  is_test?: boolean;
}
// ---------------- Test data: customers and orders typed in by hand ----------------
export interface TestCustomer { phone: string; name: string; code: string; added_at: string | null }
export interface TestOrder {
  id: number; phone: string; customer_name: string; customer_code: string; so_no: string; po_no: string;
  fg_item_code: string; fg_description: string; real_status: string; added_at: string | null;
}
export interface TestOrderIn { phone: string; so_no: string; po_no: string; fg_item_code: string; fg_description: string; real_status: string }
// ---------------- order auto-updates ----------------
export interface AutoUpdateConfig {
  enabled: boolean; watch: string[]; new_lines: boolean; template: string; language: string;
  params: Record<string, string>; audience: "test" | "selected" | "everyone"; max_batch: number;
  mode: "auto" | "manual" | "daily"; daily_time: string; customers: string[];
  blocked: string[];
  hours_on: boolean; hours_from: string; hours_to: string;  // sending hours, India time
  // the night digest: what changes outside the sending hours, one message per customer at digest_time
  digest_on: boolean; digest_customers: string[]; digest_template: string; digest_language: string;
  digest_params: Record<string, string>; digest_line: string; digest_time: string;
  digest_button?: string; digest_list_title: string;  // a template with a quick-reply button: the list sent on a tap
}
export interface DigestWaiting { phone: string; name: string; lines: number; text: string; tap: string; button: string; error: string }
export interface DigestSent {
  id: number; at: string | null; template: string; by: string; sent: number; failed: number;
  numbers: { phone: string; name: string; state: "sent" | "failed" | "skipped"; error: string; lines: number }[];
}
export interface AutoUpdateItem {
  id: number; at: string | null; source: string; so_no: string; po_no: string; fg_item_code: string; customer_name: string;
  is_new: boolean; changes: { field: string; label: string; old: string; new: string }[];
  status: "sent" | "held" | "queued" | "digest" | "replaced" | "discarded" | "no_number" | "repeat" | "failed"; detail: string;
  broadcast_id: number | null; handled_by: string;
  sends: { phone: string; name: string; state: "sent" | "failed" | "skipped"; error: string }[];
}
export const autoUpdates = {
  get: (status = "") => req<{ config: AutoUpdateConfig; watchable: WaField[]; held: number; queued: number; waiting: AutoUpdateItem[];
    items: AutoUpdateItem[] }>(
    `/auto-updates${status ? `?status=${status}` : ""}`),
  save: (c: AutoUpdateConfig) => req<{ ok: boolean; errors: Record<string, string>; config: AutoUpdateConfig }>(
    "/auto-updates", { method: "PUT", body: JSON.stringify(c) }),
  send: (ids: number[]) => req<{ ok: boolean; count: number; scheduled_for?: string }>("/auto-updates/send", { method: "POST", body: JSON.stringify({ ids }) }),
  discard: (ids: number[]) => req<{ ok: boolean; count: number }>("/auto-updates/discard", { method: "POST", body: JSON.stringify({ ids }) }),
  /** replaced or discarded updates, sent after all (one message per line, its current details) */
  resend: (ids: number[]) => req<{ ok: boolean; count: number; broadcast_id: number | null }>("/auto-updates/resend", { method: "POST", body: JSON.stringify({ ids }) }),
  log: (f: UpdateLogFilter, offset = 0, limit = 50) => {
    const p = new URLSearchParams({ q: f.q, status: f.status.join(","), change: f.change, from: f.from, to: f.to,
      offset: String(offset), limit: String(limit) });
    return req<{ items: AutoUpdateItem[]; total: number; counts: Record<string, number>; capped: boolean }>(`/auto-updates/log?${p}`);
  },
};
export const nightDigest = {
  get: () => req<{ on: boolean; waiting: DigestWaiting[]; recent: DigestSent[] }>("/auto-updates/digest"),
  send: (phone = "", retry = false) => req<{ ok: boolean; broadcast_id: number | null }>("/auto-updates/digest/send",
    { method: "POST", body: JSON.stringify({ phone, retry }) }),
};
export type UpdateLogFilter = { q: string; status: string[]; change: string; from: string; to: string };
export type StatusWording = Partial<Record<"en" | "hi" | "gu", string>>;
export type StatusSeen = { key: string; lines: number; example: string; default: string };
/** How a status is put together: with its date and time, the date only, or no date; and whether an
 *  item listed more than once is told once (newest) or every time (all). */
export type StatusOptions = { time: "datetime" | "date" | "off" | "custom"; style?: "short" | "detailed"; format?: StatusWording;
  date?: "text" | "slash" | "dash" | "custom"; date_format?: string;
  /** stages customers are not told about; they read hidden_text instead */
  hidden?: string[]; hidden_text?: StatusWording };
export const statusNames = {
  get: () => req<{ names: Record<string, StatusWording>; options?: StatusOptions; seen: StatusSeen[] }>("/status-names"),
  save: (names: Record<string, StatusWording>, options?: StatusOptions) => req<{ ok: boolean; names: Record<string, StatusWording>; options?: StatusOptions }>(
    "/status-names", { method: "PUT", body: JSON.stringify({ names, options }) }),
  preview: (names: Record<string, StatusWording>, options: StatusOptions, so = "") => req<OrderPreview>(
    "/status-names/preview", { method: "POST", body: JSON.stringify({ names, options, so }) }),
};
export type PreviewRow = { title: string; description: string };
export type OrderPreview = { sos: string[]; so: string; found: boolean; lines?: number;
  langs?: Record<"en" | "hi" | "gu", { reply: string; order_row: PreviewRow; item_rows: PreviewRow[]; order_line: string; item_lines: string[] }> };
export const testData = {
  list: () => req<{ customers: TestCustomer[]; orders: TestOrder[]; match_by: string; real: { customers: number; orders: number } }>("/test-data"),
  addCustomer: (c: { phone: string; name: string; code: string }) => req<TestCustomer>("/test-data/customers", { method: "POST", body: JSON.stringify(c) }),
  removeCustomer: (phone: string) => req<{ ok: boolean; orders_removed: number }>(`/test-data/customers/${phone}`, { method: "DELETE" }),
  addOrder: (o: TestOrderIn) => req<TestOrder>("/test-data/orders", { method: "POST", body: JSON.stringify(o) }),
  editOrder: (id: number, o: TestOrderIn) => req<TestOrder>(`/test-data/orders/${id}`, { method: "PUT", body: JSON.stringify(o) }),
  removeOrder: (id: number) => req<{ ok: boolean }>(`/test-data/orders/${id}`, { method: "DELETE" }),
  removeAll: () => req<{ ok: boolean; customers_removed: number; orders_removed: number }>("/test-data", { method: "DELETE" }),
};
// ---------------- Overview: conversations ----------------
export interface InsightFilters {
  days?: number; date_from?: string; date_to?: string;
  q?: string; answered?: string; outcome?: string; language?: string; known?: string;
  handover?: string; workflow?: string; delivered?: string; problems?: string;
  sort?: string; limit?: number; offset?: number;
}
/** One number's whole story inside the chosen dates. */
export interface ConversationRow {
  phone: string; name: string | null; known: boolean; signed_up: boolean;
  language: string; step: string;
  first_at: string | null; last_at: string | null;
  inbound: number; outbound: number; bot: number; workflow: number; ai: number; agent: number;
  delivered: number; problems: number; voice: number;
  /** any of "bot" | "workflow" | "person"; empty when nothing was sent back */
  answered_by: string[];
  last_outcome: string;
  workflows: string[]; workflow_titles: string[];
  with_person_now: boolean; assignee: string | null;
}
export interface InsightTotals {
  people: number; messages_in: number; messages_out: number; delivered: number;
  bot_only: number; with_workflow: number; with_person: number; with_person_now: number;
  unknown_numbers: number; signed_up: number; problems: number; voice: number;
  /** how many of `people` the filters kept */
  kept: number;
}
export interface Insights {
  range: { from: string; to: string; days: number };
  totals: InsightTotals;
  per_day: { date: string; in: number; out: number; bot: number; workflow: number; person: number }[];
  outcomes: { outcome: string; count: number }[];
  workflows: { key: string; title: string; people: number; messages: number; delivered: number }[];
  team: { key: string; people: number; messages: number; delivered: number }[];
  languages: { key: string; people: number; messages: number; delivered: number }[];
  rows: ConversationRow[];
  shown: number; offset: number; session_timeout_min: number;
}

export interface Outbound { phone: string; text: string; kind: string; at: string; options?: MenuOptions; sent?: boolean }
export interface QueueRow { id: number; phone: string; status: string; attempts: number; error: string | null; created_at: string; updated_at: string }
export interface SimResult {
  queued: { status: string; queue_id?: number; reason?: string }; queue_status?: string; queue_error?: string | null;
  inbound: Msg | null; reply: Msg | null; replies?: Msg[]; session: SessionRow | null;
}

// ======================= accounts and system controls =======================
export type Role = "owner" | "admin" | "agent";
export interface UserInfo {
  id: number | null; role: Role; username: string; name: string; phone?: string | null; email?: string | null;
  team_member_id?: number | null; active?: boolean; locked?: boolean; locked_until?: string | null;
  must_change_password?: boolean; created_at?: string | null; last_login_at?: string | null;
}
export interface SessionOut { token: string; user: UserInfo }
export interface LoginOut extends Partial<SessionOut> { otp_required?: boolean; challenge_id?: string; sent_to?: string }

export const auth = {
  state: () => at<{ needs_setup: boolean; otp_channel: string }>("/admin/api/auth", "/state"),
  setup: (body: { admin_key: string; name: string; username: string; phone: string; email: string; password: string }) =>
    at<SessionOut>("/admin/api/auth", "/setup", { method: "POST", body: JSON.stringify(body) }),
  login: (login: string, password: string) =>
    at<LoginOut>("/admin/api/auth", "/login", { method: "POST", body: JSON.stringify({ login, password, device_id: deviceId() }) }),
  otp: (challenge_id: string, code: string) =>
    at<SessionOut>("/admin/api/auth", "/otp", { method: "POST", body: JSON.stringify({ challenge_id, code, device_id: deviceId() }) }),
  me: () => at<{ user: UserInfo; setup: boolean }>("/admin/api/auth", "/me"),
  logout: () => at<{ ok: boolean }>("/admin/api/auth", "/logout", { method: "POST" }),
  changePassword: (current: string, next: string) =>
    at<SessionOut>("/admin/api/auth", "/password", { method: "POST", body: JSON.stringify({ current, new: next }) }),
  stepupStart: (action: string, password: string) =>
    at<{ challenge_id: string; sent_to: string; what: string }>("/admin/api/auth", "/stepup/start", { method: "POST", body: JSON.stringify({ action, password }) }),
  stepupFinish: (action: string, challenge_id: string, code: string) =>
    at<{ stepup_token: string }>("/admin/api/auth", "/stepup/finish", { method: "POST", body: JSON.stringify({ action, challenge_id, code }) }),
  actions: () => at<Record<string, string>>("/admin/api/auth", "/actions"),
};

export interface UserIn { role: Role; name: string; username: string; phone?: string; email?: string; password: string; active?: boolean }
export const people = {
  list: () => req<UserInfo[]>("/users"),
  create: (body: UserIn) => req<UserInfo>("/users", { method: "POST", body: JSON.stringify(body) }),
  edit: (id: number, body: Partial<UserIn> & { unlock?: boolean }) => req<UserInfo>(`/users/${id}`, { method: "PUT", body: JSON.stringify(body) }),
  remove: (id: number) => req<{ ok: boolean }>(`/users/${id}`, { method: "DELETE" }),
};

export type BotTarget = "all" | "bot" | "workflows";
export interface BotState { mode: "live" | "offline"; bot: "live" | "offline"; workflows: "live" | "offline"; changed_at: string | null; changed_by: string | null; reason: string | null; test_numbers: string[] }
export interface WatiLive {
  state: "up" | "down" | "unknown" | "simulated"; since: string | null; reason: string; last_ok_at: string | null;
  last_fail_at: string | null; last_inbound_at: string | null; last_check_at: string | null;
}
export interface Recipient { id: number; email: string; name: string | null; topics: string[]; active: boolean }
export interface ActivityItem {
  id: number; at: string; actor_id: number | null; actor: string; role: string | null; ip: string | null; user_agent: string | null;
  category: string; action: string; target: string | null; ok: boolean; detail: Record<string, unknown>; hash: string;
}
export interface ActivityFilters { q?: string; category?: string; actor?: string; ok?: string; date_from?: string; date_to?: string; limit?: number; offset?: number }
export interface BackupStatus {
  configured: boolean; error: string | null; time: string; keep_days: number;
  files: { id: string; name: string; size: number; created: string }[];
  runs: { id: number; at: string | null; ok: boolean; error: string | null; file: string | null; notes: string[] }[];
}
export interface Release { version: string; date: string; items: string[] }

function qs2(f: Record<string, unknown>): string {
  const p = Object.entries(f).filter(([, v]) => v !== undefined && v !== "" && v !== null).map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`);
  return p.length ? `?${p.join("&")}` : "";
}

export const system = {
  bot: () => req<BotState>("/system/bot"),
  setBot: (mode: "live" | "offline", reason = "", target: BotTarget = "all") =>
    req<BotState>("/system/bot", { method: "POST", body: JSON.stringify({ mode, reason, target }) }),
  wati: () => req<WatiLive>("/system/wati"),
  watiHistory: () => req<{ at: string; state: string; reason: string | null }[]>("/system/wati/history"),
  watiCheck: () => req<WatiLive>("/system/wati/check", { method: "POST" }),
  topics: () => req<{ key: string; label: string }[]>("/system/alerts/topics"),
  recipients: () => req<Recipient[]>("/system/alerts/recipients"),
  saveRecipient: (r: Omit<Recipient, "id" | "name"> & { name?: string }, id?: number) =>
    req<Recipient>(id ? `/system/alerts/recipients/${id}` : "/system/alerts/recipients", { method: id ? "PUT" : "POST", body: JSON.stringify(r) }),
  removeRecipient: (id: number) => req<{ ok: boolean }>(`/system/alerts/recipients/${id}`, { method: "DELETE" }),
  testEmail: (email: string) => req<{ ok: boolean; detail: string }>("/system/alerts/test", { method: "POST", body: JSON.stringify({ email }) }),
  sentEmails: () => req<{ id: number; at: string; to: string; topic: string | null; subject: string; ok: boolean; error: string | null }[]>("/system/alerts/sent"),
  activity: (f: ActivityFilters) => req<{ total: number; items: ActivityItem[]; categories: string[] }>(`/system/activity${qs2(f as Record<string, unknown>)}`),
  verifyActivity: () => req<{ ok: boolean; checked: number; broken_at: number | null }>("/system/activity/verify"),
  exportActivity: (f: ActivityFilters, kind: "json" | "csv") =>
    download(`/system/activity/export.${kind}${qs2({ ...f, limit: undefined, offset: undefined } as Record<string, unknown>)}`, `activity-log.${kind}`),
  recovery: () => req<{ retry_minutes: number[]; imports: Record<string, { failing: boolean; first_failed_at: string | null; retries_done: number; next_retry_at: string | null; last_error: string | null; gave_up: boolean }> }>("/system/recovery"),
  backups: () => req<BackupStatus>("/system/backups"),
  backupTest: () => req<{ ok: boolean; detail: string }>("/system/backups/test", { method: "POST" }),
  backupRun: () => req<{ ok: boolean; error: string | null; notes: string[] }>("/system/backups/run", { method: "POST" }),
  restore: (file_id: string) => req<{ restored: Record<string, number> }>("/system/backups/restore", { method: "POST", body: JSON.stringify({ file_id }) }),
  restoreUpload: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return req<{ restored: Record<string, number> }>("/system/backups/restore-upload", { method: "POST", body: fd });
  },
  version: () => req<{ version: string; released: string; commit: string | null; branch: string | null; changes: Release[] }>("/system/version"),
};


/** WATI credits: the balance WATI reports, and the paid messages this site sent (estimated at your rates). */
export type CreditRates = Partial<Record<"UTILITY" | "MARKETING" | "AUTHENTICATION", number>>;
export type CreditSettings = { rates: CreditRates; low_alert: number | null };
export type CreditBalance = { credit: number | null; currency: string; at: string | null; error: string; low_alert: number | null };
export type PaidItem = { at: string; phone: string; name: string; template: string; category: string; source: string; cost: number | null };
export type CreditReport = {
  from: string; to: string;
  now: { credit: number; welcome_credit: number; free_left: number | null; currency: string; auto_charge: boolean | null; at: string } | null;
  last_check: { ok?: boolean; error?: string; at?: string };
  config: CreditSettings;
  daily: { day: string; spent: number; topped_up: number; balance: number }[];
  history_since: string | null;
  paid: number; free_replies: number; by_source: Record<string, number>;
  per_number: { phone: string; name: string; paid: number; cost: number | null; last: string; free_replies: number }[];
  items: PaidItem[];
  check: { spent: number; topped_up: number; estimated: number | null; outside: number | null };
};
const creditQuery = (p: { days?: number; from?: string; to?: string }) =>
  new URLSearchParams({ days: String(p.days ?? 30), from: p.from ?? "", to: p.to ?? "" }).toString();
export const watiCredits = {
  get: (p: { days?: number; from?: string; to?: string }) => req<CreditReport>(`/wati-credits?${creditQuery(p)}`),
  balance: () => req<CreditBalance>("/wati-credits/balance"),
  refresh: () => req<{ ok: boolean; error?: string }>("/wati-credits/refresh", { method: "POST" }),
  save: (s: CreditSettings) => req<CreditSettings>("/wati-credits/settings", { method: "PUT", body: JSON.stringify(s) }),
  csv: (p: { days?: number; from?: string; to?: string }) => download(`/wati-credits/export.csv?${creditQuery(p)}`, `wati-paid-messages.csv`),
};

/** Runs that ended in the range, per workflow: how many, average and longest time, how they ended. */
export interface WorkflowStats {
  days: number; since_log_began: string | null;
  workflows: Record<string, { runs: number; avg_seconds: number | null; max_seconds: number | null; outcomes: Record<string, number> }>;
}
