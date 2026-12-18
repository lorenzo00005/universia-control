import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useMessageNotifications } from "./hooks/useMessageNotifications";
import { resetAudioForTests, resetNotificationSupportForTests, setActiveConversation } from "./notifications";

const T0 = new Date("2026-12-18T15:00:00Z").getTime();

class FakeSocket {
  static last: FakeSocket;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() { FakeSocket.last = this; }
  close() {}
  emit(event: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(event) })); }
  open() { act(() => this.onopen?.()); }
}

let tonesPlayed = 0;
class FakeAudioContext {
  state = "running";
  currentTime = 0;
  destination = {};
  resume() { return Promise.resolve(); }
  createGain() {
    return { gain: { value: 1, setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {} };
  }
  createOscillator() {
    return {
      type: "sine", frequency: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {},
      start: () => { tonesPlayed += 1; }, stop() {},
    };
  }
}

const shown: FakeNotification[] = [];
class FakeNotification {
  static permission: NotificationPermission = "granted";
  static requestPermission = vi.fn(async () => FakeNotification.permission);
  onclick: (() => void) | null = null;
  close = vi.fn();
  constructor(public title: string, public options: NotificationOptions) { shown.push(this); }
}

let visible = true;
let focused = true;
const opened: number[] = [];

function Harness() {
  useMessageNotifications((id) => opened.push(id));
  return null;
}

const contact = { id: 1, chat_id: "5491111@c.us", name: "Cliente Uno", phone: "5491111" };
const conv = (id = 1) => ({
  id, number_id: 1, contact: { ...contact, id }, stage_id: null, assigned_to: null, status: "open", unread_count: 1,
  last_message_at: null, last_message_preview: null, first_inbound_at: null, first_response_at: null, campaign: null,
});
let nextId = 100;
const msg = (over: Record<string, unknown> = {}) => ({
  id: nextId++, conversation_id: 1, direction: "in", body: "hola", has_media: false, media_mimetype: null,
  ack: 0, sent_by: null, created_at: new Date(Date.now()).toISOString(), ...over,
});
const incoming = (over: Record<string, unknown> = {}, conversationId = 1) =>
  ({ type: "message", conversation: conv(conversationId), message: msg({ conversation_id: conversationId, ...over }) });

/** Monta el hook, conecta el socket y deja pasar la ventana de silencio inicial. */
function mountReady() {
  const view = render(<Harness />);
  FakeSocket.last.open();
  fireEvent.pointerDown(window); // gesto del usuario: desbloquea el audio
  vi.setSystemTime(Date.now() + 2000);
  return view;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(T0);
  tonesPlayed = 0;
  shown.length = 0;
  opened.length = 0;
  visible = true;
  focused = true;
  FakeNotification.permission = "granted";
  document.title = "Universia Control";
  localStorage.clear();
  resetAudioForTests();
  resetNotificationSupportForTests();
  setActiveConversation(null);
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("AudioContext", FakeAudioContext);
  vi.stubGlobal("Notification", FakeNotification);
  vi.spyOn(document, "visibilityState", "get").mockImplementation(() => (visible ? "visible" : "hidden"));
  vi.spyOn(document, "hasFocus").mockImplementation(() => focused);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const sounds = () => tonesPlayed / 2; // cada aviso son dos notas

describe("notificaciones de mensajes", () => {
  it("no suena ni notifica con los mensajes que mandamos nosotros", () => {
    mountReady();
    visible = false;
    FakeSocket.last.emit(incoming({ direction: "out", sent_by: 1 }));
    expect(sounds()).toBe(0);
    expect(shown).toHaveLength(0);
    expect(document.title).toBe("Universia Control");
    expect(FakeNotification.requestPermission).not.toHaveBeenCalled(); // el permiso no se pide al cargar
  });

  it("no suena con el historial que llega al abrir el panel ni con mensajes viejos", () => {
    render(<Harness />);
    FakeSocket.last.open();
    fireEvent.pointerDown(window);
    visible = false;
    // llega justo al conectar (historial / reconexión)
    FakeSocket.last.emit(incoming());
    vi.setSystemTime(Date.now() + 2000);
    // mensaje con timestamp de hace más de un minuto
    FakeSocket.last.emit(incoming({ created_at: new Date(Date.now() - 5 * 60_000).toISOString() }));
    // fecha sin zona horaria (como la manda SQLite): se toma como UTC y también es vieja
    FakeSocket.last.emit(incoming({ created_at: new Date(Date.now() - 5 * 60_000).toISOString().replace("Z", "") }));
    expect(sounds()).toBe(0);
    expect(shown).toHaveLength(0);

    FakeSocket.last.emit(incoming());
    expect(sounds()).toBe(1);
    expect(shown).toHaveLength(1);
  });

  it("al reconectar el WebSocket vuelve a ignorar lo que llega en ese momento", () => {
    mountReady();
    visible = false;
    FakeSocket.last.open(); // reconexión
    FakeSocket.last.emit(incoming());
    expect(sounds()).toBe(0);
    expect(shown).toHaveLength(0);
  });

  it("deduplica por id del mensaje", () => {
    mountReady();
    visible = false;
    const event = incoming();
    FakeSocket.last.emit(event);
    vi.setSystemTime(Date.now() + 5000);
    FakeSocket.last.emit(event);
    expect(sounds()).toBe(1);
    expect(shown).toHaveLength(1);
    expect(document.title).toBe("(1) Universia Control");
  });

  it("suena como mucho una vez por segundo", () => {
    mountReady();
    FakeSocket.last.emit(incoming());
    FakeSocket.last.emit(incoming());
    FakeSocket.last.emit(incoming());
    expect(sounds()).toBe(1);
    vi.setSystemTime(Date.now() + 1000);
    FakeSocket.last.emit(incoming());
    expect(sounds()).toBe(2);
  });

  it("cuenta en el título los mensajes no vistos en segundo plano y vuelve a normal al volver", () => {
    mountReady();
    visible = false;
    focused = false;
    FakeSocket.last.emit(incoming());
    FakeSocket.last.emit(incoming({}, 2));
    FakeSocket.last.emit(incoming());
    expect(document.title).toBe("(3) Universia Control");

    visible = true;
    focused = true;
    act(() => { document.dispatchEvent(new Event("visibilitychange")); });
    expect(document.title).toBe("Universia Control");
  });

  it("no avisa si estás mirando esa conversación con la pestaña visible, sí si es otra", () => {
    mountReady();
    setActiveConversation(1);
    FakeSocket.last.emit(incoming({}, 1));
    expect(sounds()).toBe(0);

    FakeSocket.last.emit(incoming({}, 2));
    expect(sounds()).toBe(1);
    expect(shown).toHaveLength(0); // pestaña visible: sonido sí, notificación del navegador no
    expect(document.title).toBe("Universia Control");
  });

  it("notifica en segundo plano con nombre, texto multimedia y tag por conversación; el clic abre el chat", () => {
    mountReady();
    const focus = vi.spyOn(window, "focus").mockImplementation(() => undefined);
    visible = false;
    FakeSocket.last.emit(incoming({ has_media: true, media_mimetype: "image/jpeg", body: "" }, 7));
    expect(shown).toHaveLength(1);
    expect(shown[0].title).toBe("Cliente Uno");
    expect(shown[0].options).toMatchObject({ body: "[imagen]", tag: "conversacion-7" });

    shown[0].onclick?.();
    expect(focus).toHaveBeenCalled();
    expect(opened).toEqual([7]);
  });

  it("silenciado (guardado en localStorage) no suena ni notifica", () => {
    localStorage.setItem("rcm_notify_muted", "1");
    mountReady();
    visible = false;
    FakeSocket.last.emit(incoming());
    expect(sounds()).toBe(0);
    expect(shown).toHaveLength(0);
  });

  it("si el navegador no deja crear notificaciones (Chrome en Android) sigue con sonido y contador", () => {
    vi.stubGlobal("Notification", class {
      static permission = "granted";
      static requestPermission = async () => "granted";
      constructor() { throw new TypeError("Illegal constructor"); }
    });
    mountReady();
    visible = false;
    expect(() => FakeSocket.last.emit(incoming())).not.toThrow();
    expect(sounds()).toBe(1);
    expect(document.title).toBe("(1) Universia Control");
  });
});
