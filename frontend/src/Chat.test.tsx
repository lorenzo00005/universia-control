import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Chat from "./pages/Chat";

const contact = { id: 1, chat_id: "111111111111111@lid", name: "Cliente", phone: null };
const conversation = {
  id: 1, number_id: 1, contact, stage_id: 1, assigned_to: null, status: "open", unread_count: 1,
  last_message_at: "2026-11-12T21:33:00Z", last_message_preview: "Hola",
  first_inbound_at: "2026-11-12T21:33:00Z", first_response_at: null, campaign: "black-friday",
};
const inMsg = { id: 1, conversation_id: 1, direction: "in", body: "Hola", has_media: false, media_mimetype: null, ack: 0, sent_by: null, created_at: "2026-11-12T21:33:00Z" };
const outMsg = { id: 2, conversation_id: 1, direction: "out", body: "hola como estas", has_media: false, media_mimetype: null, ack: 0, sent_by: 1, created_at: "2026-11-12T21:38:00Z" };

class FakeSocket {
  static last: FakeSocket;
  onopen: (() => void) | null = null;
  onmessage: ((e: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;
  constructor() { FakeSocket.last = this; }
  close() {}
  emit(event: unknown) { this.onmessage?.({ data: JSON.stringify(event) }); }
}

const routes: Record<string, unknown> = {
  "GET /numbers": [{ id: 1, session_name: "sesion1", label: "sesion1", phone: "549", provider: "waha", status: "WORKING", status_changed_at: "2026-11-12T21:00:00Z" }],
  "GET /stages": [{ id: 1, name: "Nuevo", position: 0, is_won: false, is_lost: false }],
  "GET /users": [{ id: 1, email: "a@a", name: "Admin", role: "admin" }],
  "GET /conversations?": [conversation],
  "GET /conversations/1/messages": [inMsg],
  "POST /conversations/1/read": null,
  "POST /conversations/1/messages": outMsg,
  "POST /conversations/1/sale": { ...conversation, stage_id: 2 },
  "GET /fx/usd-blue": { rate: 1250, source: "dolarapi", updated_at: "2026-11-17T20:57:00Z", enabled: true },
};

beforeEach(() => {
  vi.stubGlobal("WebSocket", FakeSocket);
  // Chrome reciente devuelve una Promise desde scrollIntoView: el test lo imita
  Element.prototype.scrollIntoView = vi.fn(() => Promise.resolve()) as unknown as typeof Element.prototype.scrollIntoView;
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${path}`;
    const hit = key in routes ? routes[key] : undefined;
    if (hit === undefined) return new Response(JSON.stringify({ detail: `sin mock: ${key}` }), { status: 404 });
    return hit === null ? new Response(null, { status: 204 }) : new Response(JSON.stringify(hit), { status: 200 });
  }));
});

describe("Chat", () => {
  it("sobrevive a enviar un mensaje y a los eventos en tiempo real posteriores", async () => {
    const errors: unknown[] = [];
    const onError = (e: ErrorEvent) => errors.push(e.error);
    window.addEventListener("error", onError);

    render(<Chat user={{ id: 1, email: "a@a", name: "Admin", role: "admin" }} initialConversationId={null} />);
    fireEvent.click(await screen.findByText("Cliente"));
    await screen.findByText("Hola", { selector: ".bubble" });

    fireEvent.change(screen.getByPlaceholderText("Escribí un mensaje…"), { target: { value: "hola como estas" } });
    fireEvent.click(screen.getByText("Enviar"));
    await screen.findByText(/hola como estas/);

    const rt = (event: unknown) => act(() => FakeSocket.last.emit(event));
    const out = { ...conversation, unread_count: 0, last_message_preview: "hola como estas" };
    rt({ type: "message", conversation: out, message: outMsg });
    rt({ type: "ack", message_id: 2, ack: 2 });
    rt({ type: "ack", message_id: 2, ack: 3 });
    rt({ type: "conversation", conversation: out });
    rt({ type: "message", conversation: out, message: { ...outMsg, id: 3 } });

    await waitFor(() => expect(screen.getAllByText(/hola como estas/).length).toBeGreaterThan(0));
    window.removeEventListener("error", onError);
    expect(errors).toEqual([]);
  });

  it("marca el chat como venta con monto y avisa que se envió a Meta", async () => {
    render(<Chat user={{ id: 1, email: "a@a", name: "Admin", role: "admin" }} initialConversationId={null} />);
    fireEvent.click(await screen.findByText("Cliente"));
    await screen.findByText("black-friday");

    fireEvent.change(screen.getByPlaceholderText("Monto (opcional)"), { target: { value: "15425" } });
    expect(await screen.findByText("≈ US$ 12,34 a $1.250 (blue)")).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("Monto (opcional)"), { target: { value: "15000" } });
    fireEvent.click(screen.getByText("Marcar como venta"));
    await screen.findByText("Venta registrada y enviada a Meta.");

    const calls = (fetch as unknown as { mock: { calls: [string, RequestInit][] } }).mock.calls;
    const sale = calls.find(([path]) => path === "/conversations/1/sale");
    expect(JSON.parse(sale![1].body as string)).toEqual({ value: 15000 });
  });

  it("muestra las imágenes recibidas, pedidas con el token", async () => {
    const photo = { ...inMsg, id: 5, body: "mirá", has_media: true, media_mimetype: "image/jpeg" };
    routes["GET /conversations/1/messages"] = [photo];
    routes["GET /conversations/1/messages/5/media"] = "jpeg";
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:foto") }));
    localStorage.setItem("rcm_token", "tok");

    render(<Chat user={{ id: 1, email: "a@a", name: "Admin", role: "admin" }} initialConversationId={1} />);
    const img = await screen.findByAltText("Imagen recibida");
    expect(img.getAttribute("src")).toBe("blob:foto");
    const call = vi.mocked(fetch).mock.calls.find(([p]) => p === "/conversations/1/messages/5/media");
    expect(new Headers(call?.[1]?.headers).get("Authorization")).toBe("Bearer tok");
    await screen.findByText(/mirá/);
    routes["GET /conversations/1/messages"] = [inMsg];
  });

  describe("caja de escribir", () => {
    const admin = { id: 1, email: "a@a", name: "Admin", role: "admin" };
    const posts = () => vi.mocked(fetch).mock.calls.filter(([p, init]) => p === "/conversations/1/messages" && init?.method === "POST");

    async function openChat() {
      render(<Chat user={admin} initialConversationId={1} />);
      await screen.findByText("Hola", { selector: ".bubble" });
      return screen.getByPlaceholderText("Escribí un mensaje…") as HTMLTextAreaElement;
    }

    it("es un textarea y queda con el foco al abrir la conversación", async () => {
      const box = await openChat();
      expect(box.tagName).toBe("TEXTAREA");
      await waitFor(() => expect(document.activeElement).toBe(box));
    });

    it("en computadora Enter envía y el foco vuelve a la caja, vacía", async () => {
      const box = await openChat();
      fireEvent.change(box, { target: { value: "primera línea\nsegunda línea" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await waitFor(() => expect(posts()).toHaveLength(1));
      expect(JSON.parse(posts()[0][1]!.body as string)).toEqual({ text: "primera línea\nsegunda línea" });
      await waitFor(() => expect(box.value).toBe(""));
      expect(document.activeElement).toBe(box);
    });

    it("Shift+Enter no envía (deja hacer salto de línea)", async () => {
      const box = await openChat();
      fireEvent.change(box, { target: { value: "hola" } });
      const notPrevented = fireEvent.keyDown(box, { key: "Enter", shiftKey: true });
      expect(notPrevented).toBe(true);
      expect(posts()).toHaveLength(0);
    });

    it("en celular Enter hace salto de línea y se envía con el botón sin perder el foco", async () => {
      vi.stubGlobal("matchMedia", vi.fn((q: string) => ({ matches: q === "(pointer: coarse)", media: q, addEventListener() {}, removeEventListener() {} })));
      const box = await openChat();
      fireEvent.change(box, { target: { value: "hola" } });
      expect(fireEvent.keyDown(box, { key: "Enter" })).toBe(true);
      expect(posts()).toHaveLength(0);

      const button = screen.getByText("Enviar");
      expect(fireEvent.mouseDown(button)).toBe(false); // preventDefault: el textarea no pierde el foco
      expect(fireEvent.pointerDown(button)).toBe(false);
      fireEvent.click(button);
      await waitFor(() => expect(posts()).toHaveLength(1));
      await waitFor(() => expect(box.value).toBe(""));
      expect(document.activeElement).toBe(box);
      vi.unstubAllGlobals();
    });

    it("si el envío falla, el texto queda y el foco sigue en la caja", async () => {
      const saved = routes["POST /conversations/1/messages"];
      delete routes["POST /conversations/1/messages"];
      const box = await openChat();
      fireEvent.change(box, { target: { value: "no sale" } });
      fireEvent.keyDown(box, { key: "Enter" });
      await screen.findByText(/sin mock/);
      expect(box.value).toBe("no sale");
      expect(document.activeElement).toBe(box);
      routes["POST /conversations/1/messages"] = saved;
    });
  });
});
