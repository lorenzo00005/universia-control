import type { BotDecision, BotFaq, BotInstructions, BotPhrase, BotShift, BotState, BotTestResult, Conversation, Disagreement, FxRate, Landing, LandingDesign, LandingStats, LearningJob, LearningState, Message, NumberKind, Scope, Stage, Suggestion, SuggestionContent, User, WaNumber } from "./types";

const TOKEN_KEY = "rcm_token";
export const getToken = () => localStorage.getItem(TOKEN_KEY);
export const setToken = (token: string | null) =>
  token ? localStorage.setItem(TOKEN_KEY, token) : localStorage.removeItem(TOKEN_KEY);

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function failure(res: Response): Promise<ApiError> {
  let detail = res.statusText;
  try {
    const body = await res.json();
    detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
  } catch {
    /* sin cuerpo JSON */
  }
  return new ApiError(res.status, detail);
}

function authHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  return headers;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = authHeaders(init.headers);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  const res = await fetch(path, { ...init, headers });
  if (res.status === 401 && path !== "/auth/login") {
    setToken(null);
    window.dispatchEvent(new Event("rcm-logout"));
  }
  if (!res.ok) throw await failure(res);
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

const mediaCache = new Map<string, Promise<string>>();

const json = (body: unknown) => ({ body: JSON.stringify(body) });

export const api = {
  async login(email: string, password: string): Promise<string> {
    const res = await fetch("/auth/login", {
      method: "POST",
      body: new URLSearchParams({ username: email, password }),
    });
    if (!res.ok) throw await failure(res);
    return (await res.json()).access_token as string;
  },
  me: () => request<User>("/auth/me"),
  systemInfo: () => request<{ waha_dashboard_url: string; landing_base_url: string }>("/system/info"),
  users: () => request<User[]>("/users"),

  numbers: () => request<WaNumber[]>("/numbers"),
  syncNumbers: () => request<WaNumber[]>("/numbers/sync", { method: "POST" }),
  createNumber: (session_name: string, label: string) =>
    request<WaNumber>("/numbers", { method: "POST", ...json({ session_name, label }) }),
  numberStatus: (id: number) => request<WaNumber>(`/numbers/${id}/status`),
  updateNumber: (id: number, changes: Partial<Pick<WaNumber, "kind" | "bot_enabled" | "learning_enabled">>) =>
    request<WaNumber>(`/numbers/${id}`, { method: "PATCH", ...json(changes) }),
  restartNumber: (id: number) => request<void>(`/numbers/${id}/restart`, { method: "POST" }),
  deleteNumber: (id: number) => request<void>(`/numbers/${id}`, { method: "DELETE" }),
  async qr(id: number): Promise<string> {
    const res = await fetch(`/numbers/${id}/qr`, { headers: authHeaders() });
    if (!res.ok) throw await failure(res);
    return URL.createObjectURL(await res.blob());
  },

  stages: () => request<Stage[]>("/stages"),
  conversations: (params: Record<string, string | number | boolean | undefined> = {}) => {
    const query = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => v !== undefined && query.set(k, String(v)));
    return request<Conversation[]>(`/conversations?${query}`);
  },
  messages: (id: number) => request<Message[]>(`/conversations/${id}/messages`),
  // Adjunto de un mensaje: va con el token, así que se baja como blob (un <img src> no lo mandaría)
  mediaUrl(conversationId: number, messageId: number): Promise<string> {
    const key = `${conversationId}/messages/${messageId}`;
    let url = mediaCache.get(key);
    if (!url) {
      url = fetch(`/conversations/${key}/media`, { headers: authHeaders() }).then(async (res) => {
        if (!res.ok) throw await failure(res);
        return URL.createObjectURL(await res.blob());
      });
      url.catch(() => mediaCache.delete(key)); // si falló, se reintenta la próxima vez
      mediaCache.set(key, url);
    }
    return url;
  },
  markRead: (id: number) => request<void>(`/conversations/${id}/read`, { method: "POST" }),
  sendMessage: (id: number, text: string) =>
    request<Message>(`/conversations/${id}/messages`, { method: "POST", ...json({ text }) }),
  updateConversation: (id: number, changes: Partial<Pick<Conversation, "stage_id" | "assigned_to" | "status">>) =>
    request<Conversation>(`/conversations/${id}`, { method: "PATCH", ...json(changes) }),
  // Marca el chat como venta, lo pasa a "Ganado" y envía Purchase a Meta (segundo plano)
  markSale: (id: number, value: number | null) =>
    request<Conversation>(`/conversations/${id}/sale`, { method: "POST", ...json({ value }) }),
  reactivateBot: (id: number) => request<Conversation>(`/conversations/${id}/bot/reactivate`, { method: "POST" }),
  markAttended: (id: number) => request<Conversation>(`/conversations/${id}/attended`, { method: "POST" }),

  // ---- Bot de atención (admin) ----
  bot: () => request<BotState>("/bot"),
  updateBot: (changes: Partial<Pick<BotState, "enabled" | "send_done" | "burst_wait">>) => request<BotState>("/bot", { method: "PATCH", ...json(changes) }),
  saveBotShifts: (shifts: BotShift[]) => request<BotState>("/bot/shifts", { method: "PUT", ...json(shifts) }),
  botInstructions: () => request<BotInstructions>("/bot/instructions"),
  saveBotInstructions: (text: string) => request<BotInstructions>("/bot/instructions", { method: "PUT", ...json({ text }) }),
  restoreBotInstructions: (id: number) => request<BotInstructions>(`/bot/instructions/versions/${id}/restore`, { method: "POST" }),
  // Lee un .txt o .md y devuelve el texto; no lo guarda
  async readBotInstructionsFile(file: File): Promise<string> {
    const form = new FormData();
    form.append("file", file);
    return (await request<{ text: string }>("/bot/instructions/file", { method: "POST", body: form })).text;
  },
  botFaqs: () => request<BotFaq[]>("/bot/faqs"),
  createBotFaq: (faq: Omit<BotFaq, "id">) => request<BotFaq>("/bot/faqs", { method: "POST", ...json(faq) }),
  updateBotFaq: (id: number, faq: Omit<BotFaq, "id">) => request<BotFaq>(`/bot/faqs/${id}`, { method: "PUT", ...json(faq) }),
  deleteBotFaq: (id: number) => request<void>(`/bot/faqs/${id}`, { method: "DELETE" }),
  botPhrases: () => request<BotPhrase[]>("/bot/phrases"),
  addBotPhrase: (intent: string, phrase: string, scope?: Scope) => request<BotPhrase>("/bot/phrases", { method: "POST", ...json({ intent, phrase, scope }) }),
  updateBotPhrase: (id: number, active: boolean) => request<BotPhrase>(`/bot/phrases/${id}`, { method: "PATCH", ...json({ active }) }),
  deleteBotPhrase: (id: number) => request<void>(`/bot/phrases/${id}`, { method: "DELETE" }),
  testBot: (messages: string[], number_kind?: NumberKind) => request<BotTestResult>("/bot/test", { method: "POST", ...json({ messages, number_kind }) }),
  botDecisions: () => request<BotDecision[]>("/bot/decisions"),
  correctBotDecision: (id: number, intent: string, faq_id: number | null) =>
    request<BotDecision>(`/bot/decisions/${id}/correct`, { method: "POST", ...json({ intent, faq_id }) }),

  // ---- Modo aprendizaje (admin) ----
  learning: (days: number) => request<LearningState>(`/bot/learning?days=${days}`),
  updateLearning: (changes: Partial<Pick<LearningState, "enabled" | "learn_from" | "retention_days" | "ready_percent" | "ready_conversations" | "use_real_timing">>) =>
    request<LearningState>("/bot/learning", { method: "PATCH", ...json(changes) }),
  deleteLearning: () => request<void>("/bot/learning", { method: "DELETE" }),
  deleteAdsLearning: () => request<void>("/bot/learning/publicidad", { method: "DELETE" }),
  learningPending: () => request<{ count: number; ai_error?: string | null }>("/bot/learning/pending"),
  suggestions: (singles: boolean) => request<Suggestion[]>(`/bot/learning/suggestions?singles=${singles}`),
  approveSuggestion: (id: number, changes: SuggestionContent & { scope?: Scope }) =>
    request<void>(`/bot/learning/suggestions/${id}/approve`, { method: "POST", ...json(changes) }),
  rejectSuggestion: (id: number) => request<void>(`/bot/learning/suggestions/${id}/reject`, { method: "POST" }),
  disagreements: (days: number, kind?: NumberKind) => request<Disagreement[]>(`/bot/learning/disagreements?days=${days}${kind ? `&kind=${kind}` : ""}`),
  correctLearningLog: (id: number, intent: string, faq_id: number | null) =>
    request<Disagreement>(`/bot/learning/logs/${id}/correct`, { method: "POST", ...json({ intent, faq_id }) }),
  startHistory: (days: number) => request<LearningJob>("/bot/learning/history", { method: "POST", ...json({ days }) }),
  pauseHistory: () => request<LearningJob>("/bot/learning/history/pause", { method: "POST" }),
  resumeHistory: () => request<LearningJob>("/bot/learning/history/resume", { method: "POST" }),
  previewImprove: () => request<{ enabled: boolean; model: string; groups: number; records: number; cost_usd: number | null }>("/bot/learning/improve"),
  startImprove: () => request<LearningJob>("/bot/learning/improve", { method: "POST" }),

  // Cotización del dólar blue con la que el backend convierte las ventas en pesos a USD
  usdBlue: () => request<FxRate>("/fx/usd-blue"),

  // ---- Landings ----
  landings: () => request<Landing[]>("/landings"),
  landing: (id: number) => request<Landing>(`/landings/${id}`),
  createLanding: (name: string) => request<Landing>("/landings", { method: "POST", ...json({ name }) }),
  updateLanding: (id: number, changes: Partial<Pick<Landing, "name" | "slug" | "status" | "wa_message" | "auto_redirect" | "redirect_seconds" | "all_numbers" | "number_ids">> & { domain?: string }) =>
    request<Landing>(`/landings/${id}`, { method: "PATCH", ...json(changes) }),
  saveLandingDesign: (id: number, design: LandingDesign) =>
    request<Landing>(`/landings/${id}/design`, { method: "PUT", ...json(design) }),
  saveLandingMeta: (id: number, changes: { meta_pixel_id?: string | null; meta_access_token?: string; clear_meta_token?: boolean; meta_test_event_code?: string | null }) =>
    request<Landing>(`/landings/${id}/meta`, { method: "PATCH", ...json(changes) }),
  duplicateLanding: (id: number) => request<Landing>(`/landings/${id}/duplicate`, { method: "POST" }),
  deleteLanding: (id: number) => request<void>(`/landings/${id}`, { method: "DELETE" }),
  landingStats: (id: number, days: number) => request<LandingStats>(`/landings/${id}/stats?days=${days}`),
  async uploadLandingImage(id: number, kind: "logo" | "hero" | "background", file: File): Promise<string> {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`/landings/${id}/images?kind=${kind}`, { method: "POST", body: form, headers: authHeaders() });
    if (!res.ok) throw await failure(res);
    return (await res.json()).url as string;
  },
  // HTML de la vista previa (borrador sin guardar o landing guardada), para mostrar en un iframe
  async previewDraft(design: LandingDesign, auto_redirect: boolean, redirect_seconds: number): Promise<string> {
    const res = await fetch("/landings/preview", {
      method: "POST",
      headers: authHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ design, auto_redirect, redirect_seconds }),
    });
    if (!res.ok) throw await failure(res);
    return res.text();
  },
  async previewSaved(id: number): Promise<string> {
    const res = await fetch(`/landings/${id}/preview`, { headers: authHeaders() });
    if (!res.ok) throw await failure(res);
    return res.text();
  },
};
