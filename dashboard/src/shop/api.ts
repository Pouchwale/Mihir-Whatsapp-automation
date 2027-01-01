import { req } from "../api";

export type ShopState = "queued" | "sending" | "sent" | "delivered" | "read" | "failed" | "skipped";
export interface ShopOverview {
  connected: boolean; audience: "test" | "everyone"; wati: boolean; prefix: string;
  week: Partial<Record<ShopState, number>>;
  templates_error: string | null;
  templates: { name: string; language: string; status: string; category: string | null }[];
}
export interface ShopMessage {
  id: string; phone: string; template: string; state: ShopState; error: string | null; tries: number; created_at: string; updated_at: string;
}

export const shop = {
  overview: () => req<ShopOverview>("/shop"),
  messages: (p: { state: string; phone: string; page: number; page_size: number }) =>
    req<{ total: number; items: ShopMessage[] }>(`/shop/messages?${new URLSearchParams({
      ...(p.state && { state: p.state }), phone: p.phone, page: String(p.page), page_size: String(p.page_size) })}`),
};
