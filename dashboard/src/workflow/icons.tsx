import {
  Bell, Braces, CircleHelp, CircleStop, ClipboardCheck, CornerDownRight, Database, FileText, GitBranch,
  MessageSquare, ShoppingBag, Sparkles, Tag, Timer, UserPlus, Webhook, type LucideIcon,
} from "lucide-react";
import { metaOf, type NodeKind, type NodeMeta } from "./types";

/** One icon per step type. Real icons rather than emoji: emoji render at different sizes and
 *  weights on every operating system, which is most of why the editor looked unfinished. */
export const NODE_ICON: Record<NodeKind, LucideIcon> = {
  message: MessageSquare,
  question: CircleHelp,
  product_list: ShoppingBag,
  ai_reply: Sparkles,
  template: FileText,
  condition: GitBranch,
  delay: Timer,
  jump: CornerDownRight,
  set_var: Braces,
  tags: Tag,
  subscribe: Bell,
  assign: UserPlus,
  chat_status: ClipboardCheck,
  api_request: Webhook,
  data: Database,
  end: CircleStop,
};

/** A colour per palette group, so the canvas can be read at a glance: what talks to the customer,
 *  what routes, what reaches outside. `mini` is the minimap swatch. */
export const GROUP_STYLE: Record<NodeMeta["group"], { chip: string; bar: string; mini: string }> = {
  Say: { chip: "bg-sky-100 text-sky-700", bar: "bg-pw-blue", mini: "#149EDA" },
  Route: { chip: "bg-pink-100 text-pink-800", bar: "bg-pw-pink", mini: "#FE4587" },
  Remember: { chip: "bg-pw-yellow text-ink", bar: "bg-pw-yellow", mini: "#F3E33F" },
  People: { chip: "bg-orange-100 text-orange-700", bar: "bg-pw-orange", mini: "#FF561D" },
  Outside: { chip: "bg-sky-200 text-sky-900", bar: "bg-pw-blue-shade", mini: "#0E7BAB" },
  Finish: { chip: "bg-slate-100 text-ink", bar: "bg-ink", mini: "#111111" },
};

export function styleOf(kind: NodeKind) {
  return GROUP_STYLE[metaOf(kind).group];
}

export function NodeIcon({ kind, className = "w-4 h-4" }: { kind: NodeKind; className?: string }) {
  const Icon = NODE_ICON[kind] ?? MessageSquare;
  return <Icon className={className} strokeWidth={2} aria-hidden />;
}
