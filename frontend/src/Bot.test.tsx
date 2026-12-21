import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  enabled: false, send_done: true, max_concurrent: 3, timezone: "America/Argentina/Buenos_Aires", ai_enabled: false, model: "claude-haiku-5-5",
  shifts: [{ name: "mañana", start: "07:00", end: "15:00", alias: "" }], current_shift: "mañana",
  queue: [{ id: 9, conversation_id: 1, contact: conversation.contact, number_id: 1, kind: "alias", status: "pending", not_before: "2026-12-21T20:00:00Z" }],
};
const number = { id: 1, session_name: "s1", label: "Ventas 1", phone: null, provider: "waha", kind: "principal", bot_enabled: true, status: "WORKING", status_changed_at: "" };

let calls: string[] = [];
let socket: { onmessage?: (e: { data: string }) => void };
class FakeSocket {
  onmessage?: (e: { data: string }) => void;
  constructor() { socket = this; }
  close() {}
}

beforeEach(() => {
  calls = [];
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push(`${method} ${path} ${init?.body ?? ""}`.trim());
    const reply = (body: unknown) => new Response(JSON.stringify(body), { status: 200 });
    if (path === "/bot/shifts") return reply({ ...botState, shifts: JSON.parse(String(init?.body)) });
    if (path === "/bot") return reply({ ...botState, ...(init?.body ? JSON.parse(String(init.body)) : {}) });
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

  fireEvent.click(screen.getByRole("button", { name: "Cliente" }));
  expect(open).toHaveBeenCalledWith(1);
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
