export interface User { id: number; email: string; name: string; role: string }
export type NumberKind = "publicidad" | "principal";
export interface WaNumber {
  id: number; session_name: string; label: string; phone: string | null;
  provider: string; kind: NumberKind; bot_enabled: boolean; status: string; status_changed_at: string;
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
export interface BotState {
  enabled: boolean; send_done: boolean; burst_wait: number; max_concurrent: number; timezone: string; ai_enabled: boolean; model: string;
  shifts: BotShift[]; current_shift: string | null; queue: BotQueueItem[];
}

export interface BotInstructions {
  text: string; max_chars: number;
  versions: { id: number; created_at: string; author: string | null; chars: number; preview: string }[];
}
export interface BotFaq { id: number; title: string; examples: string[]; answer: string; active: boolean }
export interface BotPhrase { id: number; intent: string; phrase: string; active: boolean }
export interface BotTestResult {
  normalized: string; intent: string; source: string; confidence: number | null; reason: string;
  faq_id: number | null; faq_title: string | null; replies: string[]; hand_off: string | null; receipt: boolean; note: string;
}
export interface BotDecision {
  id: number; conversation_id: number; contact: Contact; text: string; intent: string; source: string;
  confidence: number | null; reason: string; faq_title: string | null; corrected_to: string | null; created_at: string;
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
