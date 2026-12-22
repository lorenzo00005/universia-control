import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import { NumberTag } from "../components";
import type { BotShift, BotState, WaNumber } from "../types";
import { NUMBER_KINDS, contactName } from "../util";
import BotTraining from "./BotTraining";

const KIND_LABEL: Record<string, string> = {
  saludo: "Saludo", alias: "Alias", revisar: "Ya lo reviso", no_entendi: "No te entendí", listo: "Listo", faq: "Pregunta frecuente",
};
const QUEUE_REFRESH_MS = 5000;
const errText = (e: unknown) => (e instanceof Error ? e.message : "Error");

export function Switch({ label, hint, checked, onChange }: { label: string; hint?: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}{hint && <span className="muted small"> · {hint}</span>}</span>
    </label>
  );
}

/** Segundos sin mensajes nuevos antes de contestar. Se guarda al salir del campo. */
function BurstWait({ value, onSave }: { value: number; onSave: (v: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const save = () => {
    const seconds = Number(draft);
    if (draft !== null && draft.trim() !== "" && Number.isInteger(seconds) && seconds >= 0 && seconds <= 120 && seconds !== value) onSave(seconds);
    setDraft(null);
  };
  return (
    <label className="check">
      <input
        className="bot-seconds" type="number" min={0} max={120} value={draft ?? value} aria-label="Espera de la ráfaga"
        onChange={(e) => setDraft(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      />
      <span>segundos de espera sin mensajes nuevos<span className="muted small"> · junta los mensajes seguidos y contesta una sola vez</span></span>
    </label>
  );
}

function Shifts({ bot, onSaved }: { bot: BotState; onSaved: (b: BotState) => void }) {
  const [rows, setRows] = useState<BotShift[]>(bot.shifts);
  const [status, setStatus] = useState<{ ok: boolean; text: string } | null>(null);
  const [saving, setSaving] = useState(false);

  const edit = (index: number, changes: Partial<BotShift>) => {
    setStatus(null);
    setRows((prev) => prev.map((r, i) => (i === index ? { ...r, ...changes } : r)));
  };
  const save = async () => {
    setSaving(true);
    try {
      const updated = await api.saveBotShifts(rows);
      setRows(updated.shifts);
      onSaved(updated);
      setStatus({ ok: true, text: "Turnos guardados" });
    } catch (e) {
      setStatus({ ok: false, text: errText(e) });
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="card" aria-label="Alias por turno">
      <div>
        <h3>Alias por turno</h3>
        <span className="muted small">Iguales para todos los números. Hora de {bot.timezone}. Sin alias cargado, el chat pasa a una persona.</span>
      </div>
      <div className="bot-scroll">
        <table className="bot-table">
          <thead><tr><th>Turno</th><th>Desde</th><th>Hasta</th><th>Alias</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className={r.name === bot.current_shift ? "now" : undefined}>
                <td>{r.name}{r.name === bot.current_shift && " (ahora)"}</td>
                <td><input type="time" required value={r.start} aria-label={`Inicio ${r.name}`} onChange={(e) => edit(i, { start: e.target.value })} /></td>
                <td><input type="time" required value={r.end} aria-label={`Fin ${r.name}`} onChange={(e) => edit(i, { end: e.target.value })} /></td>
                <td><input value={r.alias} maxLength={120} placeholder="mi.alias.mp" aria-label={`Alias ${r.name}`} onChange={(e) => edit(i, { alias: e.target.value })} /></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="actions">
        <button className="primary" disabled={saving} onClick={save}>{saving ? "Guardando…" : "Guardar turnos"}</button>
        {status && <span role="status" className={status.ok ? "sale-note small" : "error"}>{status.text}</span>}
      </div>
    </section>
  );
}

export default function Bot({ onOpenChat, onPending }: { onOpenChat: (conversationId: number) => void; onPending?: (count: number) => void }) {
  const [bot, setBot] = useState<BotState | null>(null);
  const [numbers, setNumbers] = useState<WaNumber[]>([]);
  const [error, setError] = useState("");

  const load = useCallback(() => {
    api.bot().then((b) => { setBot(b); setError(""); }).catch((e) => setError(errText(e)));
  }, []);
  useEffect(() => {
    load();
    api.numbers().then(setNumbers).catch((e) => setError(errText(e)));
    const timer = window.setInterval(load, QUEUE_REFRESH_MS); // la cola cambia sola
    return () => window.clearInterval(timer);
  }, [load]);

  const update = (changes: Parameters<typeof api.updateBot>[0]) =>
    api.updateBot(changes).then(setBot).catch((e) => setError(errText(e)));
  const toggleNumber = (n: WaNumber, bot_enabled: boolean) =>
    api.updateNumber(n.id, { bot_enabled })
      .then((saved) => setNumbers((prev) => prev.map((x) => (x.id === saved.id ? saved : x))))
      .catch((e) => setError(errText(e)));

  const toggleLearning = (n: WaNumber, learning_enabled: boolean) =>
    api.updateNumber(n.id, { learning_enabled })
      .then((saved) => setNumbers((prev) => prev.map((x) => (x.id === saved.id ? saved : x))))
      .catch((e) => setError(errText(e)));

  const visible = numbers.filter((n) => n.status !== "DELETED");
  const time = (iso: string) => new Date(iso).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });

  return (
    <div className="page bot-page">
      <h2 className="page-title">Bot de atención</h2>
      {error && <div className="error">{error}</div>}
      {bot && (
        <>
          <section className="card" aria-label="General">
            <Switch label="Bot encendido" hint="también hay que encenderlo en cada número" checked={bot.enabled} onChange={(enabled) => update({ enabled })} />
            <Switch label="Avisar “listo” al marcar la venta" checked={bot.send_done} onChange={(send_done) => update({ send_done })} />
            <BurstWait value={bot.burst_wait} onSave={(burst_wait) => update({ burst_wait })} />
            <span className="muted small">
              Escribe en hasta {bot.max_concurrent} chats a la vez (BOT_MAX_CONCURRENT).{" "}
              {bot.ai_enabled ? `Lo que las reglas no entienden lo clasifica ${bot.model}.` : "Funciona solo con reglas: no hay ANTHROPIC_API_KEY."}
            </span>
          </section>

          <section className="card" aria-label="Números">
            <h3>Números</h3>
            {visible.length === 0 && <p className="muted small">Todavía no hay números cargados.</p>}
            {NUMBER_KINDS.map(({ kind, title }) => {
              const group = visible.filter((n) => n.kind === kind);
              return group.length > 0 && (
                <div key={kind}>
                  <span className="muted small">{title}</span>
                  {group.map((n) => <Switch key={n.id} label={n.label} checked={n.bot_enabled} onChange={(v) => toggleNumber(n, v)} />)}
                </div>
              );
            })}
          </section>

          <Shifts bot={bot} onSaved={setBot} />

          <section className="card" aria-label="Cola">
            <h3>Mensajes en cola <span className="muted">({bot.queue.length})</span></h3>
            {bot.queue.length === 0 ? <p className="muted small">No hay mensajes esperando.</p> : (
              <div className="bot-scroll">
                <table className="bot-table">
                  <thead><tr><th>Cliente</th><th>Número</th><th>Mensaje</th><th>Sale</th></tr></thead>
                  <tbody>
                    {bot.queue.map((q) => (
                      <tr key={q.id}>
                        <td><button className="ghost small" onClick={() => onOpenChat(q.conversation_id)}>{contactName(q.contact)}</button></td>
                        <td><NumberTag id={q.number_id} label={numbers.find((n) => n.id === q.number_id)?.label ?? "—"} /></td>
                        <td>{KIND_LABEL[q.kind] ?? q.kind}</td>
                        <td>{q.status === "pending" ? time(q.not_before) : "Escribiendo…"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <BotTraining
            aiEnabled={bot.ai_enabled} onOpenChat={onOpenChat}
            learning={{ numbers: visible, onToggleNumber: toggleLearning, hasAliases: bot.shifts.some((s) => s.alias.trim()), onPending }}
          />
        </>
      )}
    </div>
  );
}
