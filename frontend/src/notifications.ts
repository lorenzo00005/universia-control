import type { Conversation, Message, RealtimeEvent } from "./types";
import { contactName } from "./util";

/**
 * Avisos de mensajes entrantes: sonido corto (Web Audio), notificación del navegador y
 * contador en el título de la pestaña. Solo funciona con el panel abierto en alguna pestaña.
 */

export const MAX_AGE_MS = 60_000; // mensajes más viejos que esto no avisan
export const SOUND_GAP_MS = 1_000; // como mucho un sonido por segundo
export const QUIET_AFTER_CONNECT_MS = 1_500; // al (re)conectar el WebSocket no se avisa nada

const MUTED_KEY = "rcm_notify_muted";
const BANNER_KEY = "rcm_notify_banner_closed";

// ---------- preferencias (localStorage puede fallar en modo privado o con cookies bloqueadas) ----------

function readFlag(key: string): boolean {
  try {
    return localStorage.getItem(key) === "1";
  } catch {
    return false;
  }
}

function writeFlag(key: string, value: boolean) {
  try {
    if (value) localStorage.setItem(key, "1");
    else localStorage.removeItem(key);
  } catch {
    /* sin almacenamiento: la preferencia dura hasta recargar */
  }
}

export const loadMuted = () => readFlag(MUTED_KEY);
export const saveMuted = (muted: boolean) => writeFlag(MUTED_KEY, muted);
export const loadBannerClosed = () => readFlag(BANNER_KEY);
export const saveBannerClosed = (closed: boolean) => writeFlag(BANNER_KEY, closed);

// ---------- conversación abierta en el chat (WhatsApp Web no avisa si la estás mirando) ----------

let activeConversation: number | null = null;
export const setActiveConversation = (id: number | null) => {
  activeConversation = id;
};
export const getActiveConversation = () => activeConversation;

// ---------- sonido ----------

type AudioCtor = typeof AudioContext;
let audio: AudioContext | null = null;

function audioCtor(): AudioCtor | undefined {
  const w = window as unknown as { AudioContext?: AudioCtor; webkitAudioContext?: AudioCtor };
  return w.AudioContext ?? w.webkitAudioContext;
}

/** Se llama en el primer clic o tecla: los navegadores no dejan sonar audio sin un gesto previo. */
export function unlockAudio() {
  try {
    if (!audio) {
      const Ctor = audioCtor();
      if (!Ctor) return;
      audio = new Ctor();
    }
    if (audio.state === "suspended") void audio.resume().catch(() => undefined);
  } catch {
    audio = null;
  }
}

/** Dos notas cortas tipo "pop" que suben (sonido propio, generado; no es el de WhatsApp). */
export function playPop() {
  const ctx = audio;
  if (!ctx) return;
  try {
    if (ctx.state === "suspended") void ctx.resume().catch(() => undefined);
    const master = ctx.createGain();
    master.gain.value = 0.22; // volumen moderado
    master.connect(ctx.destination);
    const t0 = ctx.currentTime + 0.01;
    const notes: [number, number][] = [[740, 0], [1110, 0.085]]; // fa#5 y do#6, una quinta arriba
    for (const [freq, offset] of notes) {
      const osc = ctx.createOscillator();
      const env = ctx.createGain();
      osc.type = "sine";
      osc.frequency.setValueAtTime(freq * 1.06, t0 + offset);
      osc.frequency.exponentialRampToValueAtTime(freq, t0 + offset + 0.03); // leve caída: suena a "pop"
      env.gain.setValueAtTime(0.0001, t0 + offset);
      env.gain.exponentialRampToValueAtTime(1, t0 + offset + 0.008);
      env.gain.exponentialRampToValueAtTime(0.0001, t0 + offset + 0.13);
      osc.connect(env);
      env.connect(master);
      osc.start(t0 + offset);
      osc.stop(t0 + offset + 0.15);
    }
  } catch {
    /* sin audio: se sigue con notificación y contador */
  }
}

/** Solo para tests: olvida el AudioContext creado. */
export function resetAudioForTests() {
  audio = null;
}

// ---------- notificaciones del navegador ----------

export type PermissionState = "unsupported" | NotificationPermission;
let constructorBroken = false; // Chrome en Android tiene Notification pero `new Notification()` tira error

export function notificationPermission(): PermissionState {
  if (constructorBroken || typeof window === "undefined" || typeof window.Notification === "undefined") return "unsupported";
  try {
    return window.Notification.permission;
  } catch {
    return "unsupported";
  }
}

export async function requestNotificationPermission(): Promise<PermissionState> {
  if (notificationPermission() === "unsupported") return "unsupported";
  try {
    const result = await window.Notification.requestPermission();
    return result ?? window.Notification.permission;
  } catch {
    return notificationPermission();
  }
}

export interface NotificationRequest {
  title: string;
  body: string;
  tag: string;
  onClick: () => void;
}

export function showBrowserNotification(req: NotificationRequest) {
  if (notificationPermission() !== "granted") return;
  try {
    const n = new window.Notification(req.title, { body: req.body, tag: req.tag });
    n.onclick = () => {
      try {
        window.focus();
      } catch {
        /* nada */
      }
      req.onClick();
      n.close();
    };
  } catch {
    constructorBroken = true; // a partir de acá: solo sonido + contador
  }
}

export function resetNotificationSupportForTests() {
  constructorBroken = false;
}

// ---------- texto del aviso ----------

export function mediaLabel(message: Pick<Message, "has_media" | "media_mimetype">): string {
  if (!message.has_media) return "";
  const mime = message.media_mimetype ?? "";
  if (mime === "" || mime.startsWith("image/")) return "[imagen]";
  if (mime.startsWith("audio/")) return "[audio]";
  if (mime.startsWith("video/")) return "[video]";
  return "[archivo]";
}

export function notificationBody(message: Message): string {
  const label = mediaLabel(message);
  const text = (message.body ?? "").trim();
  if (label && text) return `${label} ${text}`;
  return label || text || "Mensaje nuevo";
}

/** El backend puede mandar fechas sin zona horaria (SQLite): se toman como UTC. */
export function parseTimestamp(iso: string): number {
  const hasZone = /(Z|[+-]\d\d:?\d\d)$/i.test(iso);
  return Date.parse(hasZone ? iso : `${iso}Z`);
}

// ---------- lógica de cuándo avisar ----------

export interface NotifierDeps {
  now: () => number;
  isVisible: () => boolean;
  hasFocus: () => boolean;
  activeConversation: () => number | null;
  isMuted: () => boolean;
  playSound: () => void;
  notify: (req: NotificationRequest) => void;
  setTitle: (title: string) => void;
  baseTitle: string;
  openConversation: (id: number) => void;
}

export type Outcome = "ignored" | "silent" | "alerted";

export class MessageNotifier {
  private seen = new Set<number>();
  private unseen = 0;
  private lastSound = -Infinity;
  private quietUntil = 0;

  constructor(private deps: NotifierDeps) {}

  /** Ignora lo que llegue en los próximos `ms` (conexión o reconexión del WebSocket). */
  quiet(ms = QUIET_AFTER_CONNECT_MS) {
    this.quietUntil = Math.max(this.quietUntil, this.deps.now() + ms);
  }

  /** Marca mensajes como ya vistos (por ejemplo, el historial cargado). */
  markSeen(ids: Iterable<number>) {
    for (const id of ids) this.remember(id);
  }

  get unseenCount() {
    return this.unseen;
  }

  /** La pestaña volvió a estar visible y con foco: el título vuelve a la normalidad. */
  backInFront() {
    if (!this.inBackground() && this.unseen > 0) {
      this.unseen = 0;
      this.deps.setTitle(this.deps.baseTitle);
    }
  }

  reset() {
    this.unseen = 0;
    this.deps.setTitle(this.deps.baseTitle);
  }

  handle(event: RealtimeEvent): Outcome {
    if (event.type === "attention") return this.attention(event.conversation, event.reason);
    if (event.type !== "message") return "ignored";
    const { message, conversation } = event;
    if (this.seen.has(message.id)) return "ignored";
    this.remember(message.id);
    if (message.direction !== "in") return "ignored";
    const now = this.deps.now();
    if (now < this.quietUntil) return "ignored";
    const sentAt = parseTimestamp(message.created_at);
    if (Number.isFinite(sentAt) && now - sentAt > MAX_AGE_MS) return "ignored";

    const background = this.inBackground();
    if (!background && this.deps.activeConversation() === conversation.id) return "ignored";

    if (background) {
      this.unseen += 1;
      this.deps.setTitle(`(${this.unseen}) ${this.deps.baseTitle}`);
    }
    if (this.deps.isMuted()) return "silent";

    if (now - this.lastSound >= SOUND_GAP_MS) {
      this.lastSound = now;
      this.deps.playSound();
    }
    if (background) {
      this.deps.notify({
        title: contactName(conversation.contact),
        body: notificationBody(message),
        tag: `conversacion-${conversation.id}`,
        onClick: () => this.deps.openConversation(conversation.id),
      });
    }
    return "alerted";
  }

  /** El bot pide una persona: avisa aunque la conversación esté abierta. */
  private attention(conversation: Conversation, reason: "receipt" | "human"): Outcome {
    const now = this.deps.now();
    if (now < this.quietUntil) return "ignored";
    if (this.deps.isMuted()) return "silent";
    if (now - this.lastSound >= SOUND_GAP_MS) {
      this.lastSound = now;
      this.deps.playSound();
    }
    if (this.inBackground()) {
      const name = contactName(conversation.contact);
      this.deps.notify({
        title: reason === "receipt" ? `Comprobante de ${name}` : `${name} necesita atención`,
        body: reason === "receipt" ? "Revisá el pago y marcá la venta." : "El bot dejó de responder en este chat.",
        tag: `conversacion-${conversation.id}`,
        onClick: () => this.deps.openConversation(conversation.id),
      });
    }
    return "alerted";
  }

  private inBackground() {
    return !this.deps.isVisible() || !this.deps.hasFocus();
  }

  private remember(id: number) {
    this.seen.add(id);
    if (this.seen.size > 2000) {
      // no crece para siempre: se olvidan los más viejos
      const oldest = this.seen.values().next().value;
      if (oldest !== undefined) this.seen.delete(oldest);
    }
  }
}
