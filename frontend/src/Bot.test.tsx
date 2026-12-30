import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { MessageNotifier } from "./notifications";
import Bot from "./pages/Bot";
import Chat from "./pages/Chat";
import type { Conversation } from "./types";

const admin = { id: 1, email: "a@a", name: "Admin", role: "admin" };
const conversation = {
  id: 1, number_id: 1, contact: { id: 1, chat_id: "1@lid", name: "Cliente", phone: null }, stage_id: null, assigned_to: null,
  status: "open", unread_count: 0, last_message_at: null, last_message_preview: "Hola", first_inbound_at: null, first_response_at: null,
  campaign: null, bot_active: false, needs_human: false, receipt_pending: false,
  alias_sent: "sol.tarde", alias_shift: "tarde", alias_sent_at: "2026-12-21T20:00:00Z",
} as Conversation;
const botState = {
  enabled: false, send_done: true, burst_wait: 10, max_concurrent: 3, timezone: "America/Argentina/Buenos_Aires",
  ai: {
    provider: "deepseek", model: "deepseek-flash", status: "activa", error: null, retry_at: null, learning: true,
    calls_today: 4, tokens_in_today: 1200, tokens_out_today: 60,
  } as Record<string, unknown>,
  shifts: [{ name: "mañana", start: "07:00", end: "15:00", alias: "" }], current_shift: "mañana",
  queue: [{ id: 9, conversation_id: 1, contact: conversation.contact, number_id: 1, kind: "alias", status: "pending", not_before: "2026-12-21T20:00:00Z" }],
};
const number = { id: 1, session_name: "s1", label: "Ventas 1", phone: null, provider: "waha", kind: "principal", bot_enabled: true, status: "WORKING", status_changed_at: "" };

const instructions = {
  text: "Vendemos fichas", max_chars: 20000,
  versions: [
    { id: 2, created_at: "2026-12-21T20:00:00Z", author: "Admin", chars: 15, preview: "Vendemos fichas" },
    { id: 1, created_at: "2026-12-20T20:00:00Z", author: "Admin", chars: 5, preview: "Vieja" },
  ],
};
const faq = { id: 7, title: "Horarios", examples: ["a qué hora abren"], answer: "De 9 a 21", active: true };
const phrase = { id: 3, intent: "pide_alias", phrase: "me pasas el alias", active: true };
const decision = {
  id: 5, conversation_id: 1, contact: conversation.contact, text: "tirame el numerito", intent: "otra_cosa", source: "nada",
  confidence: null, reason: "x", faq_title: null, corrected_to: null, created_at: "2026-12-21T20:00:00Z",
  ai_provider: "deepseek", ai_model: "deepseek-flash", ai_tokens_in: 300, ai_tokens_out: 15,
};
const testResult = {
  normalized: "hola alias", intent: "pide_alias", source: "regla", confidence: 0.9, reason: "frase «alias»",
  faq_id: null, faq_title: null, replies: ["Hola! Cómo va?", "El alias es sol.tarde"], hand_off: null, receipt: false, note: "",
};

const learning = {
  enabled: true, learn_from: "principal", ads: { observations: 0, suggestions: 0 }, retention_days: 90, ready_percent: 95, ready_conversations: 200, use_real_timing: false, min_samples: 30, ai_enabled: false,
  pending: 0, cards: [], timing: [], history: null, improve: null,
};

let calls: string[] = [];
let ai: Record<string, unknown> = {};
let socket: { onmessage?: (e: { data: string }) => void };
class FakeSocket {
  onmessage?: (e: { data: string }) => void;
  constructor() { socket = this; }
  close() {}
}

beforeEach(() => {
  calls = [];
  ai = {};
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push(`${method} ${path} ${init?.body ?? ""}`.trim());
    const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    if (path === "/bot/shifts") return reply({ ...botState, shifts: JSON.parse(String(init?.body)) });
    if (path === "/bot/instructions/file") return reply({ text: "Desde el archivo" });
    if (path === "/bot/instructions/versions/1/restore") return reply({ ...instructions, text: "Vieja" });
    if (path === "/bot/instructions") return reply({ ...instructions, ...(init?.body ? JSON.parse(String(init.body)) : {}) });
    if (path === "/bot/faqs") return reply(method === "GET" ? [faq] : faq);
    if (path.startsWith("/bot/faqs/")) return reply(faq);
    if (path === "/bot/phrases") return reply(method === "GET" ? [phrase] : phrase);
    if (path.startsWith("/bot/phrases/")) return method === "DELETE" ? new Response(null, { status: 204 }) : reply(phrase);
    if (path === "/bot/test") return reply(testResult);
    if (path.startsWith("/bot/learning?")) return reply(learning);
    if (path === "/bot/decisions") return reply([decision]);
    if (path === "/bot/decisions/5/correct") return reply({ ...decision, corrected_to: "pide_alias" });
    if (path === "/bot") return reply({ ...botState, ai: { ...botState.ai, ...ai }, ...(init?.body ? JSON.parse(String(init.body)) : {}) });
    if (path === "/numbers") return reply([number]);
    if (path === "/numbers/1") return reply({ ...number, ...JSON.parse(String(init?.body)) });
    if (path.endsWith("/bot/reactivate")) return reply({ ...conversation, bot_active: true });
    if (path.endsWith("/attended")) return reply(conversation);
    if (path.startsWith("/conversations?needs_attention")) return reply([]);
    if (path.startsWith("/conversations?")) return reply([conversation]);
    if (path.endsWith("/read")) return new Response(null, { status: 204 });
    return reply([]);
  }));
});

it("el panel del bot guarda interruptores y alias, y muestra la cola", async () => {
  const open = vi.fn();
  render(<Bot onOpenChat={open} />);
  fireEvent.click(await screen.findByLabelText(/Bot encendido/));
  await waitFor(() => expect(calls).toContain('PATCH /bot {"enabled":true}'));
  fireEvent.click(await screen.findByLabelText("Ventas 1"));
  await waitFor(() => expect(calls).toContain('PATCH /numbers/1 {"bot_enabled":false}'));

  fireEvent.change(screen.getByLabelText("Alias mañana"), { target: { value: "sol.nuevo" } });
  fireEvent.click(screen.getByText("Guardar turnos"));
  await screen.findByText("Turnos guardados");
  expect(calls).toContain('PUT /bot/shifts [{"name":"mañana","start":"07:00","end":"15:00","alias":"sol.nuevo"}]');

  fireEvent.change(screen.getByLabelText("Espera de la ráfaga"), { target: { value: "20" } });
  fireEvent.blur(screen.getByLabelText("Espera de la ráfaga"));
  await waitFor(() => expect(calls).toContain('PATCH /bot {"burst_wait":20}'));

  fireEvent.click(screen.getAllByRole("button", { name: "Cliente" })[0]);
  expect(open).toHaveBeenCalledWith(1);
});

it("muestra el proveedor de IA, su estado y los tokens de hoy", async () => {
  const onAiError = vi.fn();
  render(<Bot onOpenChat={vi.fn()} onAiError={onAiError} />);
  const card = within(await screen.findByRole("region", { name: "Inteligencia artificial" }));
  expect(card.getByText("DeepSeek · deepseek-flash")).toBeTruthy();
  expect(card.getByText("Activa")).toBeTruthy();
  expect(card.getByText(/^1\.260 \(1\.200 de entrada y 60 de salida, en 4 consultas\)$/)).toBeTruthy();
  expect(card.queryByRole("alert")).toBeNull();
  await waitFor(() => expect(onAiError).toHaveBeenLastCalledWith(null));
  expect(await screen.findByText("deepseek · deepseek-flash · 315 tokens")).toBeTruthy(); // registro de decisiones
});

it.each([
  [{ status: "error", error: "saldo insuficiente", retry_at: "2026-12-21T20:00:00Z" }, "Desactivada por error"],
  [{ status: "sin_clave" }, "Sin clave"],
  [{ status: "apagada", provider: "none", model: "", learning: false }, "Apagada"],
])("avisa cuando la IA no está disponible: %o", async (state, label) => {
  ai = state;
  const onAiError = vi.fn();
  render(<Bot onOpenChat={vi.fn()} onAiError={onAiError} />);
  const card = within(await screen.findByRole("region", { name: "Inteligencia artificial" }));
  expect(card.getByText(label)).toBeTruthy();
  if (state.status === "error") {
    expect(card.getByRole("alert").textContent).toContain("saldo insuficiente");
    await waitFor(() => expect(onAiError).toHaveBeenLastCalledWith("saldo insuficiente"));
  } else expect(card.queryByRole("alert")).toBeNull();
});

it("las instrucciones se cuentan, se cargan de un archivo, se guardan y se restauran", async () => {
  render(<Bot onOpenChat={vi.fn()} />);
  const field = await screen.findByLabelText("Instrucciones y contexto del negocio");
  await waitFor(() => expect((field as HTMLTextAreaElement).value).toBe("Vendemos fichas"));
  expect(screen.getByLabelText("Caracteres usados").textContent).toBe("15 / 20.000 caracteres");
  expect(screen.getByText(/se manda completo en cada consulta de IA/)).toBeTruthy();

  fireEvent.change(field, { target: { value: "x".repeat(20_001) } });
  expect((screen.getByText("Guardar instrucciones") as HTMLButtonElement).disabled).toBe(true);

  fireEvent.change(screen.getByLabelText("Archivo de instrucciones"), { target: { files: [new File(["x"], "contexto.md")] } });
  await waitFor(() => expect((field as HTMLTextAreaElement).value).toBe("Desde el archivo"));
  fireEvent.click(screen.getByText("Guardar instrucciones"));
  await screen.findByText("Instrucciones guardadas");
  expect(calls).toContain('PUT /bot/instructions {"text":"Desde el archivo"}');

  fireEvent.click(screen.getByText("Restaurar"));
  await screen.findByText("Versión restaurada");
  expect((field as HTMLTextAreaElement).value).toBe("Vieja");
});

it("edita preguntas frecuentes y frases, prueba mensajes y corrige una decisión", async () => {
  render(<Bot onOpenChat={vi.fn()} />);
  fireEvent.change(await screen.findByLabelText("Respuesta Horarios"), { target: { value: "De 8 a 22" } });
  fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
  await waitFor(() => expect(calls).toContain('PUT /bot/faqs/7 {"title":"Horarios","answer":"De 8 a 22","active":true,"examples":["a qué hora abren"]}'));

  fireEvent.change(screen.getByLabelText("Nueva frase"), { target: { value: "tirame alias" } });
  fireEvent.click(screen.getByRole("button", { name: "Agregar" }));
  await screen.findByText("Frase agregada");
  expect(calls).toContain('POST /bot/phrases {"intent":"pide_alias","phrase":"tirame alias"}');
  fireEvent.click(screen.getByLabelText("Quitar me pasas el alias"));
  await waitFor(() => expect(calls).toContain("DELETE /bot/phrases/3"));

  fireEvent.change(screen.getByLabelText("Mensajes de prueba"), { target: { value: "hola\n\nalias" } });
  fireEvent.click(screen.getByRole("button", { name: "Probar" }));
  await screen.findByText("El alias es sol.tarde");
  expect(calls).toContain('POST /bot/test {"messages":["hola","alias"]}');

  fireEvent.click(screen.getByText("Corregir"));
  fireEvent.change(screen.getByLabelText("Intención correcta"), { target: { value: "faq:7" } });
  fireEvent.click(screen.getByText("Guardar corrección"));
  await waitFor(() => expect(calls).toContain('POST /bot/decisions/5/correct {"intent":"faq","faq_id":7}'));
});

it("el chat muestra el alias, reactiva el bot y etiqueta lo que necesita atención", async () => {
  render(<Chat user={admin} initialConversationId={1} />);
  await screen.findByText("sol.tarde");
  fireEvent.click(await screen.findByText("Reactivar bot"));
  await screen.findByText("Bot activo");

  act(() => socket.onmessage?.({ data: JSON.stringify({
    type: "attention", reason: "receipt", conversation: { ...conversation, receipt_pending: true, needs_human: true },
  }) }));
  await screen.findByText("Comprobante");
  await screen.findByText("Necesita humano");
  expect(screen.getByRole("button", { name: "Necesitan atención 1" })).toBeTruthy();

  fireEvent.click(screen.getByText("Marcar como atendido"));
  await waitFor(() => expect(screen.queryByText("Comprobante")).toBeNull());
  expect(screen.getByRole("button", { name: "Necesitan atención" })).toBeTruthy();
});

it("un comprobante suena y notifica, salvo en silencio", () => {
  const playSound = vi.fn();
  const notify = vi.fn();
  let muted = false;
  const notifier = new MessageNotifier({
    now: () => 10_000, isVisible: () => false, hasFocus: () => false, activeConversation: () => 1, isMuted: () => muted,
    playSound, notify, setTitle: () => undefined, baseTitle: "x", openConversation: () => undefined,
  });
  expect(notifier.handle({ type: "attention", reason: "receipt", conversation })).toBe("alerted");
  expect(playSound).toHaveBeenCalledTimes(1);
  expect(notify.mock.calls[0][0].title).toBe("Comprobante de Cliente");
  muted = true;
  expect(notifier.handle({ type: "attention", reason: "human", conversation })).toBe("silent");
});
