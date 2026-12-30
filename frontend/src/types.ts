export interface User { id: number; email: string; name: string; role: string }
export type NumberKind = "publicidad" | "principal";
export type Scope = "todos" | NumberKind; // para qué números vale una frase o pregunta
export interface WaNumber {
  id: number; session_name: string; label: string; phone: string | null;
  provider: string; kind: NumberKind; bot_enabled: boolean; learning_enabled?: boolean; status: string; status_changed_at: string;
}
export interface Stage { id: number; name: string; position: number; is_won: boolean; is_lost: boolean }
export interface Contact { id: number; chat_id: string; name: string | null; phone: string | null }
export interface Conversation {
  id: number; number_id: number; contact: Contact; stage_id: number | null;
  assigned_to: number | null; status: string; unread_count: number;
  last_message_at: string | null; last_message_preview: string | null;
  first_inbound_at: string | null; first_response_at: string | null;
  campaign: string | null;
  bot_active: boolean; needs_human: boolean; receipt_pending: boolean;
  alias_sent: string | null; alias_shift: string | null; alias_sent_at: string | null;
}
export interface Message {
  id: number; conversation_id: number; direction: "in" | "out"; body: string;
  has_media: boolean; media_mimetype: string | null; ack: number; sent_by: number | null; is_bot: boolean; created_at: string;
}
export type RealtimeEvent =
  | { type: "message"; conversation: Conversation; message: Message }
  | { type: "conversation"; conversation: Conversation }
  | { type: "attention"; reason: "receipt" | "human"; conversation: Conversation }
  | { type: "session"; number_id: number; status: string }
  | { type: "ack"; message_id: number; ack: number };

export interface BotShift { name: string; start: string; end: string; alias: string }
export interface BotQueueItem {
  id: number; conversation_id: number; contact: Contact; number_id: number; kind: string; status: string; not_before: string;
}
/** Estado de la IA. La clave nunca llega al navegador. */
export interface BotAi {
  provider: "none" | "anthropic" | "deepseek"; model: string; status: "activa" | "sin_clave" | "error" | "apagada";
  error: string | null; retry_at: string | null; learning: boolean; calls_today: number; tokens_in_today: number; tokens_out_today: number;
}
export interface BotState {
  enabled: boolean; send_done: boolean; burst_wait: number; max_concurrent: number; timezone: string; ai: BotAi;
  shifts: BotShift[]; current_shift: string | null; queue: BotQueueItem[];
}

export interface BotInstructions {
  text: string; max_chars: number;
  versions: { id: number; created_at: string; author: string | null; chars: number; preview: string }[];
}
export interface BotFaq { id: number; title: string; examples: string[]; answer: string; active: boolean; scope?: Scope }
export interface BotPhrase { id: number; intent: string; phrase: string; active: boolean; scope?: Scope }
export interface BotTestResult {
  normalized: string; intent: string; source: string; confidence: number | null; reason: string;
  faq_id: number | null; faq_title: string | null; replies: string[]; hand_off: string | null; receipt: boolean; note: string;
}
export interface BotDecision {
  id: number; conversation_id: number; contact: Contact; text: string; intent: string; source: string;
  confidence: number | null; reason: string; faq_title: string | null; corrected_to: string | null; created_at: string;
  ai_provider?: string | null; ai_model?: string | null; ai_tokens_in?: number | null; ai_tokens_out?: number | null;
}

export interface LearningCard {
  number_kind: NumberKind; observed: number; agreement: number | null; coverage: number | null; precision: number | null; unanswered: number;
  ready: boolean; ready_agreement: number | null; ready_compared: number; progress: number;
}
export interface LearningTiming {
  number_kind: NumberKind; shift: string; seconds_p25: number; seconds_p50: number; seconds_p75: number;
  cps_p25: number | null; cps_p50: number | null; cps_p75: number | null; samples: number;
}
export interface LearningJob { status: "corriendo" | "pausado" | "terminado" | "error"; days: number; done: number; total: number; added: number; error: string | null }
export type LearnFrom = "principal" | "publicidad" | "ambos";
export interface LearningState {
  enabled: boolean; learn_from: LearnFrom; ads: { observations: number; suggestions: number }; retention_days: number; ready_percent: number; ready_conversations: number; use_real_timing: boolean; min_samples: number;
  ai_enabled: boolean; pending: number; cards: LearningCard[]; timing: LearningTiming[]; history: LearningJob | null; improve: LearningJob | null;
}
export interface SuggestionContent { phrase?: string | null; title?: string | null; examples?: string[] | null; answer?: string | null }
export interface Suggestion {
  id: number; type: "frase" | "faq"; scope: Scope; intent: string; content: SuggestionContent; support: number; improved: boolean; created_at: string;
}
export interface Disagreement {
  id: number; conversation_id: number; contact: Contact; number_kind: NumberKind; text: string; intent: string; would_reply: string;
  response: string | null; gave_alias: boolean; corrected_to: string | null; created_at: string;
}

export interface FxRate { rate: number; source: "dolarapi" | "cache" | "fallback"; updated_at: string | null; enabled: boolean }

export interface LandingDesign {
  kicker: string; title: string; highlight: string; subtitle: string; cta_text: string; cta_note: string;
  trust_text: string; benefits: string[]; badges: string[]; footer: string;
  align: "left" | "center" | "right";
  bg_color: string; primary_color: string; kicker_color: string; button_color: string; button_text_color: string; text_color: string;
  logo_url: string; hero_url: string; background_url: string; logo_size: number; hero_size: number; overlay: number;
  button_anim: "none" | "shine" | "pulse";
  aurora: boolean; stars: boolean; float_images: boolean; glass_cards: boolean; fade_in: boolean; force_motion: boolean;
  ask_name: boolean; ask_name_label: string;
  show_hero: boolean; show_benefits: boolean; show_trust: boolean; show_footer: boolean;
}
export interface Landing {
  id: number; name: string; slug: string; status: "active" | "paused"; domain: string | null; public_url: string;
  link_state: "online" | "needs_login" | "needs_approval" | "needs_https" | "starting" | "agent_offline" | null; link_auth_url: string | null; wa_message: string;
  auto_redirect: boolean; redirect_seconds: number; all_numbers: boolean; number_ids: number[];
  meta_pixel_id: string | null; has_meta_token: boolean; meta_token_hint: string | null; meta_test_event_code: string | null;
  design: LandingDesign; views: number; clicks: number; created_at: string; updated_at: string;
}
export interface LandingStats {
  days: number; views: number; clicks: number; chats: number; sales: number;
  click_rate: number | null; chat_rate: number | null;
}
