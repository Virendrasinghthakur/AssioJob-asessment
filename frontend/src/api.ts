// Typed helpers for the backend HTTP API.
// Field names follow docs/contracts.md ("HTTP API for the frontend") exactly.

import * as mock from "./mock";

// ---------- Types from the contract ----------

export type Sender = "agent" | "customer" | "ops";

export interface Message {
  id: string;
  sender: Sender;
  text: string;
  created_at: string; // ISO 8601 UTC
}

export type ConversationState =
  | "opened"
  | "collecting"
  | "awaiting_confirmation"
  | "writing"
  | "closed"
  | "handed_to_ops"
  | "opted_out";

export type Outcome =
  | "superseded" // closed because a newer conversation was started for the same shipment
  | "reattempt"
  | "address_update"
  | "prepaid"
  | "rto"
  | "opt_out"
  | "close_politely"
  | "no_reply";

export type ReasonCode =
  | "CUSTOMER_NOT_REACHABLE"
  | "ADDRESS_ISSUE"
  | "FUTURE_DELIVERY_REQUESTED"
  | "CUSTOMER_REFUSED"
  | "COD_NOT_READY";

export type Language = "en" | "hinglish" | "hi" | "ta";

export const STATES: ConversationState[] = [
  "opened",
  "collecting",
  "awaiting_confirmation",
  "writing",
  "closed",
  "handed_to_ops",
  "opted_out",
];

export const REASON_CODES: ReasonCode[] = [
  "CUSTOMER_NOT_REACHABLE",
  "ADDRESS_ISSUE",
  "FUTURE_DELIVERY_REQUESTED",
  "CUSTOMER_REFUSED",
  "COD_NOT_READY",
];

export const LANGUAGES: Language[] = ["en", "hinglish", "hi", "ta"];

export interface ConversationSummary {
  id: string;
  awb: string;
  brand: string;
  reason_code: ReasonCode;
  state: ConversationState;
  outcome: Outcome | null;
  language: Language;
  human_takeover: boolean;
  opted_out: boolean;
  customer_name: string;
  customer_phone_masked: string;
  city: string;
  last_message: string | null;
  last_message_at: string | null;
  created_at: string;
  resolved_at: string | null;
}

export interface Shipment {
  awb: string;
  brand: string;
  reason_code: ReasonCode;
  payment_mode: string;
  cod_amount: number | null;
  address_line1: string;
  landmark: string | null;
  city: string;
  pincode: string;
  customer_name: string;
  customer_phone_masked: string;
}

export interface TimelineEvent {
  id: string;
  type: string;
  detail: Record<string, unknown> | null;
  created_at: string;
}

export interface TmsWrite {
  action: string; // reattempt | address | payment-mode | rto | opt-out
  status: string; // pending | done | failed
  payload: Record<string, unknown> | null;
  attempts: number;
  error_code: string | null;
  updated_at: string;
}

export interface ChatView {
  conversation_id: string;
  state: ConversationState;
  language: Language;
  brand: string;
  messages: Message[];
  quick_replies: string[]; // tap-to-answer buttons for the last question
}

/** What comes back after the customer sends a message. */
export interface ChatReply {
  messages: Message[];
  state: ConversationState;
  quick_replies: string[];
}

export interface ConversationList {
  data: ConversationSummary[];
  total: number;
  page: number;
  per_page: number;
}

export interface ConversationDetail {
  conversation: ConversationSummary;
  shipment: Shipment;
  messages: Message[];
  timeline: TimelineEvent[];
  tms_writes: TmsWrite[];
}

export interface Metrics {
  total: number;
  contacted: number;
  resolved: number;
  rescued: number;
  rescued_pct: number; // 0 to 100
  handed_to_ops: number;
  opted_out: number;
  median_minutes_to_resolve: number | null;
  by_outcome: Record<string, number>;
  by_reason: Record<string, number>;
  cost_per_rescued_inr: number | null;
}

export interface Invite {
  text: string; // ready to send, in the customer's language, link included
  link: string;
}

export type Tone = "friendly" | "formal";
export type BrandAction = "reattempt" | "address_update" | "prepaid" | "rto";

export const TONES: Tone[] = ["friendly", "formal"];
export const BRAND_ACTIONS: BrandAction[] = ["reattempt", "address_update", "prepaid", "rto"];

export interface BrandSettings {
  tone: Tone;
  allowed_actions: BrandAction[];
  languages: Language[];
}

export interface BrandConfig extends BrandSettings {
  brand: string;
}

/** What the backend uses for a brand that has no saved settings. */
export const DEFAULT_BRAND_SETTINGS: BrandSettings = {
  tone: "friendly",
  allowed_actions: BRAND_ACTIONS,
  languages: LANGUAGES,
};

export type ListView = "needs_person" | "in_progress" | "rescued";

export interface ListFilters {
  view?: ListView;
  outcome?: string;
  state?: string;
  reason_code?: string;
  language?: string;
  brand?: string;
  q?: string;
  page?: number;
  per_page?: number;
}

// ---------- Fetch plumbing ----------

// Vite copies VITE_API_BASE into the bundle when it builds, so a build made without it would
// call localhost from every visitor's browser and only ever show "the server is not responding".
// Stop a production bundle at start-up instead, with the reason in the browser console.
// (`npm run dev` is not a production build and keeps the localhost default.)
if (import.meta.env.PROD && !import.meta.env.VITE_API_BASE) {
  throw new Error(
    "VITE_API_BASE was not set when this site was built. Set it to the public URL of the API " +
      '(or to "mock" for sample data) and build the site again.',
  );
}

export const API_BASE: string = (import.meta.env.VITE_API_BASE || "http://localhost:8000").replace(/\/$/, "");

// "mock" means: no backend, serve sample data from src/mock.ts.
export const IS_MOCK = API_BASE === "mock";

export class ApiError extends Error {
  status: number; // 0 = the server could not be reached at all
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

/** True when the request never reached the server, or the host is still starting (free hosts sleep). */
export function isServerAsleep(error: unknown): boolean {
  return error instanceof ApiError && [0, 502, 503, 504].includes(error.status);
}

async function request<T>(method: "GET" | "POST" | "PUT", path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(API_BASE + path, {
      method,
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Could not reach the server");
  }
  if (!response.ok) {
    // FastAPI puts the reason in {"detail": "..."}; fall back to the status text.
    let message = response.statusText || `Request failed (${response.status})`;
    try {
      const data = await response.json();
      if (typeof data?.detail === "string") message = data.detail;
    } catch {
      /* body was not JSON */
    }
    throw new ApiError(response.status, message);
  }
  return (await response.json()) as T;
}

function queryString(filters: ListFilters): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

/** Full URL for an SSE stream, or null in mock mode (there is nothing to stream from). */
export function eventsUrl(path: string): string | null {
  return IS_MOCK ? null : API_BASE + path;
}

// ---------- Customer chat ----------

export function getChat(conversationId: string): Promise<ChatView> {
  if (IS_MOCK) return mock.getChat(conversationId);
  return request("GET", `/api/chat/${conversationId}`);
}

/** Sends one customer message and returns the agent's new replies. */
export function sendChatMessage(conversationId: string, text: string): Promise<ChatReply> {
  if (IS_MOCK) return mock.sendChatMessage(conversationId, text);
  return request("POST", `/api/chat/${conversationId}/messages`, { text });
}

// ---------- Ops console ----------

export function listConversations(filters: ListFilters): Promise<ConversationList> {
  if (IS_MOCK) return mock.listConversations(filters);
  return request("GET", `/api/ops/conversations${queryString(filters)}`);
}

export function getConversation(id: string): Promise<ConversationDetail> {
  if (IS_MOCK) return mock.getConversation(id);
  return request("GET", `/api/ops/conversations/${id}`);
}

export function takeOver(id: string): Promise<ConversationSummary> {
  if (IS_MOCK) return mock.setTakeover(id, true);
  return request("POST", `/api/ops/conversations/${id}/takeover`);
}

export function release(id: string): Promise<ConversationSummary> {
  if (IS_MOCK) return mock.setTakeover(id, false);
  return request("POST", `/api/ops/conversations/${id}/release`);
}

export function sendOpsMessage(id: string, text: string): Promise<Message> {
  if (IS_MOCK) return mock.sendOpsMessage(id, text);
  return request("POST", `/api/ops/conversations/${id}/messages`, { text });
}

/** Prepares the message that carries the chat link. A person on the desk sends it. */
export function prepareInvite(id: string): Promise<Invite> {
  if (IS_MOCK) return mock.prepareInvite(id);
  return request("POST", `/api/ops/conversations/${id}/invite`);
}

export function getMetrics(): Promise<Metrics> {
  if (IS_MOCK) return mock.getMetrics();
  return request("GET", "/api/ops/metrics");
}

export function simulateNdr(reason_code: ReasonCode, language: Language): Promise<{ conversation_id: string; awb: string }> {
  if (IS_MOCK) return mock.simulateNdr(reason_code, language);
  return request("POST", "/api/ops/simulate-ndr", { reason_code, language });
}

// ---------- Brand settings ----------

export function listBrands(): Promise<{ data: string[] }> {
  if (IS_MOCK) return mock.listBrands();
  return request("GET", "/api/ops/brands");
}

export function listBrandConfigs(): Promise<{ data: BrandConfig[] }> {
  if (IS_MOCK) return mock.listBrandConfigs();
  return request("GET", "/api/ops/brand-config");
}

export function saveBrandConfig(brand: string, settings: BrandSettings): Promise<BrandConfig> {
  if (IS_MOCK) return mock.saveBrandConfig(brand, settings);
  return request("PUT", `/api/ops/brand-config/${encodeURIComponent(brand)}`, settings);
}
