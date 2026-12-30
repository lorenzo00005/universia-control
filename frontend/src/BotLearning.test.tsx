import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import BotLearning from "./pages/BotLearning";
import type { BotFaq, WaNumber } from "./types";

const contact = { id: 1, chat_id: "1@lid", name: "Cliente", phone: null };
const card = {
  number_kind: "publicidad", observed: 210, agreement: 0.96, coverage: 0.9, precision: null, unanswered: 4,
  ready: true, ready_agreement: 0.96, ready_compared: 205, progress: 1,
};
const base = {
  enabled: true, learn_from: "ambos", ads: { observations: 580, suggestions: 180 }, retention_days: 90, ready_percent: 95, ready_conversations: 200, use_real_timing: false, min_samples: 30, ai_enabled: true, pending: 2,
  cards: [card, { ...card, number_kind: "principal", observed: 3, ready: false, ready_compared: 3, progress: 0.015 }],
  timing: [{ number_kind: "publicidad", shift: "tarde", seconds_p25: 20, seconds_p50: 45, seconds_p75: 120, cps_p25: 1, cps_p50: 2.5, cps_p75: 4, samples: 12 }],
  history: null, improve: null,
};
const items = [
  { id: 1, type: "frase", scope: "publicidad", intent: "pide_alias", content: { phrase: "tirame el numerito" }, support: 2, improved: false, created_at: "" },
  { id: 2, type: "faq", scope: "principal", intent: "faq", content: { title: "Envíos", examples: ["hacen envios"], answer: "Sí, a [alias]" }, support: 3, improved: false, created_at: "" },
];
const wrong = {
  id: 8, conversation_id: 33, contact, number_kind: "publicidad", text: "pasa el coso", intent: "otra_cosa", would_reply: "", response: "[alias]",
  gave_alias: true, corrected_to: null, created_at: "2026-12-21T20:00:00Z",
};
const faqs: BotFaq[] = [{ id: 7, title: "Horarios", examples: [], answer: "9 a 21", active: true }];
const number = { id: 1, label: "Ventas 1", kind: "publicidad", learning_enabled: true } as WaNumber;

let calls: string[] = [];
let state: Record<string, unknown>;

beforeEach(() => {
  calls = [];
  state = base;
  vi.stubGlobal("confirm", vi.fn(() => true));
  vi.stubGlobal("fetch", vi.fn(async (path: string, init?: RequestInit) => {
    calls.push(`${init?.method ?? "GET"} ${path} ${init?.body ?? ""}`.trim());
    const reply = (body: unknown, status = 200) => new Response(status === 204 ? null : JSON.stringify(body), { status });
    if (path === "/bot/learning/suggestions/2/approve" && init?.body === "{}") return reply({ detail: "Tiene datos tapados" }, 422);
    if (/\/(approve|reject)$/.test(path) || init?.method === "DELETE") return reply(null, 204);
    if (path.startsWith("/bot/learning/suggestions")) return reply(items);
    if (path.startsWith("/bot/learning/disagreements")) return reply([wrong]);
    if (path === "/bot/learning/improve" && !init?.method) return reply({ enabled: true, model: "claude-haiku-5-5", groups: 12, records: 40, cost_usd: 0.0021 });
    return reply(state);
  }));
});

const props = { numbers: [number], faqs, hasAliases: true, onToggleNumber: vi.fn(), onChanged: vi.fn(), onOpenChat: vi.fn(), onPending: vi.fn() };
const show = async (extra = {}) => {
  render(<BotLearning {...props} {...extra} />);
  await screen.findByText("Sugerencias pendientes (2)");
};

it("muestra una tarjeta por tipo, filtra y cambia el período", async () => {
  await show();
  const ads = screen.getByRole("group", { name: "Publicidad" });
  expect(within(ads).getByText("Listo para encender")).toBeTruthy();
  expect(within(ads).getByText("210")).toBeTruthy();
  expect(within(screen.getByRole("group", { name: "Principales" })).queryByText("Listo para encender")).toBeNull();
  expect(props.onPending).toHaveBeenCalledWith(2);
  expect(screen.getByText(/solo mira el mensaje actual, los últimos 5 mensajes y las listas aprobadas/)).toBeTruthy();
  expect(screen.getByText("20 s / 45 s / 2 min")).toBeTruthy();
  expect(screen.queryByRole("alert")).toBeNull();

  fireEvent.click(screen.getByRole("button", { name: "Principales" }));
  expect(screen.queryByRole("group", { name: "Publicidad" })).toBeNull();
  await screen.findByText("Sugerencias pendientes (1)");
  await waitFor(() => expect(calls).toContain("GET /bot/learning/disagreements?days=30&kind=principal"));
  fireEvent.change(screen.getByLabelText("Período"), { target: { value: "7" } });
  await waitFor(() => expect(calls).toContain("GET /bot/learning?days=7"));
});

it("aprueba, edita antes de aprobar y rechaza sugerencias", async () => {
  await show();
  fireEvent.click(screen.getByRole("button", { name: "Aprobar tirame el numerito" }));
  await waitFor(() => expect(calls).toContain("POST /bot/learning/suggestions/1/approve {}"));
  await waitFor(() => expect(props.onChanged).toHaveBeenCalled());

  fireEvent.click(screen.getByRole("button", { name: "Aprobar Envíos" }));
  await screen.findByText("Tiene datos tapados");
  fireEvent.click(screen.getByRole("button", { name: "Editar Envíos" }));
  fireEvent.change(screen.getByLabelText("Respuesta de Envíos"), { target: { value: "Sí" } });
  fireEvent.change(screen.getByLabelText("Alcance de Envíos"), { target: { value: "todos" } });
  fireEvent.click(screen.getByRole("button", { name: "Aprobar Envíos" }));
  await waitFor(() => expect(calls).toContain('POST /bot/learning/suggestions/2/approve {"title":"Envíos","examples":["hacen envios"],"answer":"Sí","scope":"todos"}'));

  fireEvent.click(screen.getByLabelText("Ver también frases de una sola conversación"));
  await waitFor(() => expect(calls).toContain("GET /bot/learning/suggestions?singles=true"));
});

it("rechaza, corrige un desacuerdo y abre el chat", async () => {
  await show();
  fireEvent.click(screen.getByRole("button", { name: "Rechazar tirame el numerito" }));
  await waitFor(() => expect(calls).toContain("POST /bot/learning/suggestions/1/reject"));
  fireEvent.click(screen.getByRole("button", { name: "Cliente" }));
  expect(props.onOpenChat).toHaveBeenCalledWith(33);
  fireEvent.click(screen.getByText("Corregir"));
  fireEvent.change(screen.getByLabelText("Intención correcta"), { target: { value: "pide_alias" } });
  fireEvent.click(screen.getByText("Guardar corrección"));
  await waitFor(() => expect(calls).toContain('POST /bot/learning/logs/8/correct {"intent":"pide_alias","faq_id":null}'));
});

it("los interruptores, el historial y el borrado llaman a la API", async () => {
  state = { ...base, history: { status: "pausado", days: 90, done: 2, total: 5, added: 9, error: null } };
  await show({ hasAliases: false });
  expect(screen.getByRole("alert").textContent).toMatch(/Cargá los alias/);
  expect(screen.getByText(/2 de 5 conversaciones, 9 registros nuevos/)).toBeTruthy();
  fireEvent.click(screen.getByText("Reanudar"));
  await waitFor(() => expect(calls).toContain("POST /bot/learning/history/resume"));
  fireEvent.change(screen.getByLabelText("Días de historial"), { target: { value: "45" } });
  fireEvent.click(screen.getByText("Analizar historial"));
  await waitFor(() => expect(calls).toContain('POST /bot/learning/history {"days":45}'));
  fireEvent.click(screen.getByLabelText("Aprendizaje encendido"));
  await waitFor(() => expect(calls).toContain('PATCH /bot/learning {"enabled":false}'));
  fireEvent.click(screen.getByLabelText("Usar tiempos reales"));
  await waitFor(() => expect(calls).toContain('PATCH /bot/learning {"use_real_timing":true}'));
  fireEvent.click(screen.getByLabelText("Observar Ventas 1"));
  expect(props.onToggleNumber).toHaveBeenCalledWith(number, false);

  vi.mocked(window.confirm).mockReturnValueOnce(false);
  fireEvent.click(screen.getByText("Borrar datos de aprendizaje"));
  expect(calls).not.toContain("DELETE /bot/learning");
  fireEvent.click(screen.getByText("Borrar datos de aprendizaje"));
  await screen.findByText("Datos de aprendizaje borrados");
  expect(calls).toContain("DELETE /bot/learning");
});

it("elige de qué números aprender y avisa si no hay ninguno", async () => {
  await show();
  expect(screen.queryByText(/no se aprende de ningún número/)).toBeNull();
  fireEvent.change(screen.getByLabelText("Aprender de"), { target: { value: "publicidad" } });
  await waitFor(() => expect(calls).toContain('PATCH /bot/learning {"learn_from":"publicidad"}'));
});

it("con solo principales, los de publicidad no se observan", async () => {
  state = { ...base, learn_from: "principal" };
  await show();
  expect([...(screen.getByLabelText("Aprender de") as HTMLSelectElement).options].map((o) => o.text)).toEqual(["Solo principales de venta", "Solo publicidad", "Ambos"]);
  const toggle = screen.getByLabelText("Observar Ventas 1 (no se observa: es de publicidad)") as HTMLInputElement;
  expect([toggle.disabled, toggle.checked]).toEqual([true, false]);
  expect(screen.getByText(/no se aprende de ningún número/)).toBeTruthy();
});

it("borra los datos de publicidad solo si se confirma", async () => {
  await show();
  expect(screen.getByText(/580 observaciones y 180 sugerencias pendientes/)).toBeTruthy();
  vi.mocked(window.confirm).mockReturnValueOnce(false);
  fireEvent.click(screen.getByText("Borrar datos de publicidad"));
  expect(vi.mocked(window.confirm).mock.calls[0][0]).toMatch(/580 observaciones, 180 sugerencias/);
  expect(calls).not.toContain("DELETE /bot/learning/publicidad");
  fireEvent.click(screen.getByText("Borrar datos de publicidad"));
  await screen.findByText("Datos de publicidad borrados");
  expect(calls).toContain("DELETE /bot/learning/publicidad");
  expect(calls).not.toContain("DELETE /bot/learning");
});

it("la IA avisa cuánto manda y cuánto cuesta antes de pedirle nada", async () => {
  await show();
  vi.mocked(window.confirm).mockReturnValueOnce(false);
  fireEvent.click(screen.getByText("Mejorar sugerencias con IA"));
  await waitFor(() => expect(window.confirm).toHaveBeenCalledTimes(1));
  expect(vi.mocked(window.confirm).mock.calls[0][0]).toMatch(/40 mensajes en 12 grupos a claude-haiku-5-5 \(unos US\$ 0,0021\)/);
  expect(calls).not.toContain("POST /bot/learning/improve");
  fireEvent.click(screen.getByText("Mejorar sugerencias con IA"));
  await waitFor(() => expect(calls).toContain("POST /bot/learning/improve"));
});
