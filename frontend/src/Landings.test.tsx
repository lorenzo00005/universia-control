import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import Landings from "./pages/Landings";

const landing = {
  id: 5, name: "prueba1", slug: "prueba1-2", status: "active", domain: null,
  public_url: "https://prueba1-2.tail3eb56f.ts.net", link_state: "online", link_auth_url: null,
  wa_message: "Hola {ref}", auto_redirect: false, redirect_seconds: 5, all_numbers: true, number_ids: [],
  meta_pixel_id: null, has_meta_token: false, meta_token_hint: null, meta_test_event_code: null,
  design: {}, views: 0, clicks: 0, created_at: "2026-12-17T13:00:00Z", updated_at: "2026-12-17T13:00:00Z",
};

let patchResult: Response;

beforeEach(() => {
  patchResult = new Response(JSON.stringify(landing), { status: 200 });
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method === "GET" && path === "/landings") return new Response(JSON.stringify([landing]), { status: 200 });
    if (method === "GET" && path === "/numbers") return new Response("[]", { status: 200 });
    if (method === "PATCH" && path === "/landings/5") return patchResult;
    if (path.includes("preview")) return new Response("<html></html>", { status: 200 });
    return new Response(JSON.stringify({ detail: `sin mock: ${method} ${path}` }), { status: 404 });
  }));
});

async function openEditor() {
  render(<Landings />);
  fireEvent.click(await screen.findByText("Editar"));
}

describe("Landings: guardar", () => {
  it("confirma el guardado al lado del botón", async () => {
    await openEditor();
    fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    const ok = await screen.findByText("✓ Guardado");
    expect(ok.closest(".lp-save")).not.toBeNull();
  });

  it("muestra el error al lado del botón si no se pudo guardar", async () => {
    patchResult = new Response(JSON.stringify({ detail: "Ya existe una landing con esa ruta" }), { status: 409 });
    await openEditor();
    fireEvent.click(screen.getByRole("button", { name: "Guardar" }));
    const errs = await screen.findAllByText("Ya existe una landing con esa ruta");
    expect(errs.some((e) => e.closest(".lp-save"))).toBe(true);
  });
});
