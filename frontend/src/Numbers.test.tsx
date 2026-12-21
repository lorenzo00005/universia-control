import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import Chat from "./pages/Chat";
import Numbers from "./pages/Numbers";

const admin = { id: 1, email: "a@a", name: "Admin", role: "admin" };
const num = (id: number, label: string, kind: string) => ({
  id, session_name: `s${id}`, label, phone: null, provider: "waha", kind, status: "WORKING", status_changed_at: "2026-11-12T21:00:00Z",
});
let numbers = [num(1, "Ventas 1", "principal"), num(2, "Ads 1", "publicidad")];
let calls: string[] = [];

class FakeSocket { close() {} }

beforeEach(() => {
  numbers = [num(1, "Ventas 1", "principal"), num(2, "Ads 1", "publicidad")];
  calls = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${path} ${init?.body ?? ""}`.trim());
    if (init?.method === "PATCH") {
      numbers = numbers.map((n) => (path === `/numbers/${n.id}` ? { ...n, ...JSON.parse(String(init.body)) } : n));
      return new Response(JSON.stringify(numbers[0]), { status: 200 });
    }
    return new Response(JSON.stringify(path.startsWith("/numbers") ? numbers : []), { status: 200 });
  }));
});

it("separa los números por tipo y permite moverlos", async () => {
  render(<Numbers user={admin} />);
  const ads = await screen.findByRole("region", { name: "Números de publicidad" });
  expect(within(ads).getByText("Ads 1")).toBeTruthy();
  expect(within(ads).queryByText("Ventas 1")).toBeNull();

  fireEvent.change(screen.getByLabelText("Tipo de Ventas 1"), { target: { value: "publicidad" } });
  await waitFor(() => expect(within(screen.getByRole("region", { name: "Números de publicidad" })).getByText("Ventas 1")).toBeTruthy());
  expect(calls).toContain('PATCH /numbers/1 {"kind":"publicidad"}');
});

it("un operador no ve el selector de tipo", async () => {
  render(<Numbers user={{ ...admin, role: "operator" }} />);
  await screen.findByText("Ads 1");
  expect(screen.queryByLabelText("Tipo de Ads 1")).toBeNull();
});

it("el chat filtra la lista por tipo de número", async () => {
  render(<Chat user={admin} initialConversationId={null} />);
  await screen.findByRole("option", { name: "Ventas 1" });
  fireEvent.click(screen.getByRole("button", { name: "Publicidad" }));
  await waitFor(() => expect(calls).toContain("GET /conversations?number_kind=publicidad"));
  expect(screen.queryByRole("option", { name: "Ventas 1" })).toBeNull();
});
