import { useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { BotFaq, Disagreement, LearnFrom, LearningCard, LearningJob, LearningState, NumberKind, Scope, Suggestion, WaNumber } from "../types";
import { contactName } from "../util";
import { Correct, ScopeSelect, Status, errText, intentLabel, percent, when, type Note } from "./BotTraining";

const REFRESH_MS = 30_000;
const JOB_REFRESH_MS = 2_000; // mientras hay algo corriendo
const KIND_LABEL: Record<NumberKind, string> = { publicidad: "Publicidad", principal: "Principales" };
const LEARN_FROM: { id: LearnFrom; label: string }[] = [
  { id: "principal", label: "Solo principales de venta" },
  { id: "publicidad", label: "Solo publicidad" },
  { id: "ambos", label: "Ambos" },
];
const PERIODS = [7, 30, 90, 365];

const seconds = (n: number) => (n < 90 ? `${Math.round(n)} s` : `${(n / 60).toLocaleString("es-AR", { maximumFractionDigits: 1 })} min`);
const speed = (n: number | null) => (n === null ? "—" : n.toLocaleString("es-AR", { maximumFractionDigits: 1 }));

function Toggle({ label, checked, disabled, onChange }: { label: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

/** Número que se guarda al salir del campo. */
function NumberField({ label, value, max, onSave }: { label: string; value: number; max: number; onSave: (v: number) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const save = () => {
    const n = Number(draft);
    if (draft !== null && Number.isInteger(n) && n >= 1 && n <= max && n !== value) onSave(n);
    setDraft(null);
  };
  return (
    <label className="learn-field small">
      <span>{label}</span>
      <input
        type="number" min={1} max={max} value={draft ?? value} onChange={(e) => setDraft(e.target.value)} onBlur={save}
        onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
      />
    </label>
  );
}

function Card({ card, state }: { card: LearningCard; state: LearningState }) {
  const title = KIND_LABEL[card.number_kind];
  return (
    <div className="learn-card" role="group" aria-label={title}>
      <h4>{title}{card.ready && <span className="learn-ready">Listo para encender</span>}</h4>
      <dl>
        <dt>Conversaciones observadas</dt><dd>{card.observed}</dd>
        <dt>Coincide con el equipo</dt><dd>{percent(card.agreement)}</dd>
        <dt title="De los pedidos de alias que contestó el equipo, cuántos habría detectado el bot">Cobertura del alias</dt><dd>{percent(card.coverage)}</dd>
        <dt title="De los pedidos que detectó el bot, en cuántos el equipo entregó el alias">Precisión del alias</dt><dd>{percent(card.precision)}</dd>
        <dt>Sin respuesta del equipo</dt><dd>{card.unanswered}</dd>
      </dl>
      <progress max={1} value={card.progress} aria-label={`Avance de ${title} hacia el umbral`} />
      <span className="muted small">
        {card.ready_compared} de {state.ready_conversations} conversaciones con respuesta · {percent(card.ready_agreement)} de {state.ready_percent}% de coincidencia.
        Cuenta todo lo guardado y no enciende nada.
      </span>
    </div>
  );
}

function SuggestionRow({ item, onDone }: { item: Suggestion; onDone: () => void }) {
  const [editing, setEditing] = useState(false);
  const [phrase, setPhrase] = useState(item.content.phrase ?? "");
  const [title, setTitle] = useState(item.content.title ?? "");
  const [examples, setExamples] = useState((item.content.examples ?? []).join("\n"));
  const [answer, setAnswer] = useState(item.content.answer ?? "");
  const [scope, setScope] = useState<Scope>(item.scope);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const isPhrase = item.type === "frase";
  const name = (isPhrase ? item.content.phrase : item.content.title) ?? "";
  const run = (action: Promise<unknown>) => {
    setBusy(true);
    setError("");
    action.then(onDone).catch((e) => { setError(errText(e)); setBusy(false); });
  };
  const approve = () => run(api.approveSuggestion(item.id, !editing ? {} : isPhrase
    ? { phrase, scope }
    : { title, examples: examples.split("\n").filter((e) => e.trim()), answer, scope }));
  return (
    <li>
      <span className="muted small">
        {isPhrase ? `Frase para “${intentLabel(item.intent)}”` : "Pregunta frecuente"} · {item.scope} · {item.support} {item.support === 1 ? "conversación" : "conversaciones"}
        {item.improved && " · redactada con IA"}
      </span>
      {!editing ? (
        <div>
          <strong>{name}</strong>
          {!isPhrase && (
            <>
              <span className="muted small bot-cut">{(item.content.examples ?? []).join(" / ")}</span>
              <div className="learn-answer small">{item.content.answer}</div>
            </>
          )}
        </div>
      ) : (
        <div className="learn-edit">
          {isPhrase ? <input value={phrase} maxLength={300} aria-label={`Frase de ${name}`} onChange={(e) => setPhrase(e.target.value)} /> : (
            <>
              <input value={title} maxLength={120} aria-label={`Título de ${name}`} onChange={(e) => setTitle(e.target.value)} />
              <textarea rows={3} value={examples} aria-label={`Ejemplos de ${name}`} onChange={(e) => setExamples(e.target.value)} />
              <textarea rows={3} value={answer} maxLength={2000} aria-label={`Respuesta de ${name}`} onChange={(e) => setAnswer(e.target.value)} />
            </>
          )}
          <ScopeSelect value={scope} label={`Alcance de ${name}`} onChange={setScope} />
        </div>
      )}
      <div className="bot-row-actions">
        <button className="primary small" disabled={busy} aria-label={`Aprobar ${name}`} onClick={approve}>Aprobar</button>
        <button className="small" disabled={busy} aria-label={`${editing ? "Cancelar" : "Editar"} ${name}`} onClick={() => setEditing(!editing)}>{editing ? "Cancelar" : "Editar"}</button>
        <button className="ghost small" disabled={busy} aria-label={`Rechazar ${name}`} onClick={() => run(api.rejectSuggestion(item.id))}>Rechazar</button>
      </div>
      {error && <div className="error">{error}</div>}
    </li>
  );
}

function History({ job, retention, onChange }: { job: LearningJob | null; retention: number; onChange: (action: Promise<unknown>) => void }) {
  const [days, setDays] = useState(90);
  const running = job?.status === "corriendo";
  return (
    <div className="learn-block">
      <h4>Historial</h4>
      <span className="muted small">Revisa los mensajes ya guardados de los números elegidos en “Aprender de”, solo con reglas. Repetirlo no duplica nada. Llega hasta los {retention} días que se conservan los registros.</span>
      <div className="actions">
        <input className="bot-seconds" type="number" min={1} max={730} value={days} aria-label="Días de historial" onChange={(e) => setDays(Number(e.target.value))} />
        <span className="small">días</span>
        <button disabled={running || !Number.isInteger(days) || days < 1 || days > 730} onClick={() => onChange(api.startHistory(days))}>Analizar historial</button>
        {running && <button className="ghost" onClick={() => onChange(api.pauseHistory())}>Pausar</button>}
        {(job?.status === "pausado" || job?.status === "error") && <button onClick={() => onChange(api.resumeHistory())}>Reanudar</button>}
      </div>
      {job && (
        <>
          <progress max={Math.max(job.total, 1)} value={job.status === "terminado" ? Math.max(job.total, 1) : job.done} aria-label="Avance del historial" />
          <span className="muted small" role="status">
            {{ corriendo: "Analizando", pausado: "En pausa", terminado: "Terminado", error: "Error" }[job.status]}: {Math.min(job.done, job.total)} de {job.total} conversaciones, {job.added} registros nuevos.
          </span>
          {job.error && <div className="error">{job.error}</div>}
        </>
      )}
    </div>
  );
}

function Improve({ state, onChange }: { state: LearningState; onChange: (action: Promise<unknown>) => void }) {
  const job = state.improve;
  const running = job?.status === "corriendo";
  const ask = async () => {
    const p = await api.previewImprove();
    if (p.groups === 0) return window.alert("Todavía no hay grupos de preguntas para mandar.");
    const cost = p.cost_usd === null ? "costo desconocido para este modelo" : `unos US$ ${p.cost_usd.toLocaleString("es-AR", { maximumSignificantDigits: 2 })}`;
    if (window.confirm(`Se van a mandar ${p.records} mensajes en ${p.groups} grupos a ${p.model} (${cost}), con los datos personales tapados. La IA solo propone borradores. ¿Seguir?`)) {
      onChange(api.startImprove());
    }
  };
  return (
    <>
      <button disabled={!state.ai_enabled || running} title={state.ai_enabled ? undefined : "No hay una IA para el aprendizaje (BOT_AI_PROVIDER y BOT_LEARNING_USE_AI en el .env)"} onClick={() => { ask().catch((e) => onChange(Promise.reject(e))); }}>
        {running ? "La IA está trabajando…" : "Mejorar sugerencias con IA"}
      </button>
      {job?.status === "terminado" && <span className="muted small">La IA mejoró {job.added}.</span>}
      {job?.status === "error" && <span className="error">{job.error}</span>}
    </>
  );
}

export default function BotLearning({ numbers, faqs, hasAliases, onToggleNumber, onChanged, onOpenChat, onPending }: {
  numbers: WaNumber[]; faqs: BotFaq[]; hasAliases: boolean; onToggleNumber: (n: WaNumber, on: boolean) => void;
  onChanged: () => void; onOpenChat: (conversationId: number) => void; onPending?: (count: number) => void;
}) {
  const [state, setState] = useState<LearningState | null>(null);
  const [items, setItems] = useState<Suggestion[]>([]);
  const [rows, setRows] = useState<Disagreement[]>([]);
  const [kind, setKind] = useState<NumberKind | "">("");
  const [days, setDays] = useState(30);
  const [singles, setSingles] = useState(false);
  const [note, setNote] = useState<Note>(null);

  const load = useCallback(() =>
    Promise.all([api.learning(days), api.suggestions(singles), api.disagreements(days, kind || undefined)]).then(([s, list, wrong]) => {
      setState(s);
      setItems(list);
      setRows(wrong);
      onPending?.(s.pending);
    }), [days, singles, kind, onPending]);
  const running = state?.history?.status === "corriendo" || state?.improve?.status === "corriendo";
  useEffect(() => {
    const refresh = () => { load().catch((e) => setNote({ ok: false, text: errText(e) })); };
    refresh();
    const timer = window.setInterval(refresh, running ? JOB_REFRESH_MS : REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load, running]);

  const run = (action: Promise<unknown>, done?: string) => {
    action.then(load).then(() => setNote(done ? { ok: true, text: done } : null)).catch((e) => setNote({ ok: false, text: errText(e) }));
  };
  const save = (changes: Parameters<typeof api.updateLearning>[0]) => run(api.updateLearning(changes));
  const wipe = () => {
    if (window.confirm("¿Borrar todo lo observado, los tiempos y las sugerencias pendientes? Lo que ya aprobaste sigue funcionando, lo rechazado no se vuelve a proponer y los chats no se tocan.")) {
      run(api.deleteLearning(), "Datos de aprendizaje borrados");
    }
  };

  const wipeAds = (ads: LearningState["ads"]) => {
    if (window.confirm(`¿Borrar lo aprendido de los números de publicidad (${ads.observations} observaciones, ${ads.suggestions} sugerencias pendientes y sus tiempos)? No se puede deshacer. Lo de los principales, lo que ya aprobaste o rechazaste y los chats no se tocan.`)) {
      run(api.deleteAdsLearning(), "Datos de publicidad borrados");
    }
  };

  if (!state) return <section className="card" aria-label="Aprendizaje"><h3>Aprendizaje</h3><Status note={note} /></section>;
  const shown = items.filter((s) => !kind || s.scope === kind || s.scope === "todos");
  const learnsFrom = (n: WaNumber) => state.learn_from === "ambos" || n.kind === state.learn_from;
  const timing = state.timing.filter((t) => !kind || t.number_kind === kind);
  return (
    <section className="card" aria-label="Aprendizaje">
      <div>
        <h3>Aprendizaje {state.pending > 0 && <span className="badge">{state.pending}</span>}</h3>
        <span className="muted small">
          Mientras el equipo atiende, anota qué habría hecho el bot y lo compara. No manda mensajes ni cambia nada: vos aprobás cada mejora.
          Al responder, el bot solo mira el mensaje actual, los últimos 5 mensajes y las listas aprobadas; el historial no se revisa en cada respuesta.
        </span>
      </div>
      {!hasAliases && (
        <div className="learn-warning small" role="alert">
          Cargá los alias que usa el equipo en “Alias por turno” antes de analizar. Sin eso solo se reconocen los CBU/CVU y los alias de tres
          palabras con puntos, y la coincidencia, la cobertura y la precisión salen mal.
        </div>
      )}
      <Status note={note} />

      <div className="learn-switches">
        <Toggle label="Aprendizaje encendido" checked={state.enabled} onChange={(enabled) => save({ enabled })} />
        <label className="check">
          <span>Aprender de</span>
          <select value={state.learn_from} aria-label="Aprender de" onChange={(e) => save({ learn_from: e.target.value as LearnFrom })}>
            {LEARN_FROM.map((o) => <option key={o.id} value={o.id}>{o.label}</option>)}
          </select>
        </label>
        {numbers.map((n) => (
          <Toggle
            key={n.id} label={`Observar ${n.label}${learnsFrom(n) ? "" : ` (no se observa: ${n.kind === "publicidad" ? "es de publicidad" : "es principal"})`}`}
            checked={learnsFrom(n) && (n.learning_enabled ?? true)} disabled={!state.enabled || !learnsFrom(n)} onChange={(v) => onToggleNumber(n, v)}
          />
        ))}
      </div>
      {state.enabled && !numbers.some(learnsFrom) && (
        <div className="learn-warning small">
          Ahora no se aprende de ningún número: no hay ninguno de tipo {state.learn_from === "publicidad" ? "publicidad" : "principal de venta"}. El tipo se cambia en la pestaña Números.
        </div>
      )}
      <div className="learn-filters">
        <span className="muted small">
          Guardado de números de publicidad: {state.ads.observations} observaciones y {state.ads.suggestions} sugerencias pendientes (incluye las que
          todavía no se muestran por tener pocas conversaciones).
        </span>
        <button className="danger small" disabled={state.ads.observations + state.ads.suggestions === 0} onClick={() => wipeAds(state.ads)}>Borrar datos de publicidad</button>
      </div>

      <div className="learn-filters">
        <div className="segmented" role="group" aria-label="Tipo de número">
          {([["", "Todos"], ["publicidad", "Publicidad"], ["principal", "Principales"]] as const).map(([id, label]) => (
            <button key={label} className={kind === id ? "on" : ""} aria-pressed={kind === id} onClick={() => setKind(id)}>{label}</button>
          ))}
        </div>
        <select value={days} aria-label="Período" onChange={(e) => setDays(Number(e.target.value))}>
          {PERIODS.map((d) => <option key={d} value={d}>Últimos {d} días</option>)}
        </select>
      </div>
      <div className="learn-cards">
        {state.cards.filter((c) => !kind || c.number_kind === kind).map((c) => <Card key={c.number_kind} card={c} state={state} />)}
      </div>

      <div className="learn-block">
        <h4>Sugerencias pendientes ({shown.length})</h4>
        <div className="actions">
          <Toggle label="Ver también frases de una sola conversación" checked={singles} onChange={setSingles} />
          <Improve state={state} onChange={run} />
        </div>
        {shown.length === 0 ? <p className="muted small">No hay sugerencias por ahora.</p> : (
          <ul className="learn-suggestions">
            {shown.map((s) => <SuggestionRow key={`${s.id}-${s.improved}`} item={s} onDone={() => { run(Promise.resolve()); onChanged(); }} />)}
          </ul>
        )}
      </div>

      <div className="learn-block">
        <h4>Tiempos reales del equipo</h4>
        <Toggle label="Usar tiempos reales" checked={state.use_real_timing} onChange={(use_real_timing) => save({ use_real_timing })} />
        <span className="muted small">Con {state.min_samples} muestras o más, el bot espera y escribe como el equipo en ese turno. Con menos, usa las demoras de siempre.</span>
        {timing.length > 0 && (
          <div className="bot-scroll">
            <table className="bot-table">
              <thead><tr><th>Números</th><th>Turno</th><th>Responde en (p25 / p50 / p75)</th><th>Letras por segundo</th><th>Muestras</th></tr></thead>
              <tbody>
                {timing.map((t) => (
                  <tr key={`${t.number_kind}-${t.shift}`}>
                    <td>{KIND_LABEL[t.number_kind]}</td><td>{t.shift}</td>
                    <td>{seconds(t.seconds_p25)} / {seconds(t.seconds_p50)} / {seconds(t.seconds_p75)}</td>
                    <td>{speed(t.cps_p25)} / {speed(t.cps_p50)} / {speed(t.cps_p75)}</td>
                    <td>{t.samples}{t.samples < state.min_samples && <span className="muted"> (faltan)</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="learn-block">
        <h4>Desacuerdos <span className="muted small">últimos 100</span></h4>
        <span className="muted small">“Corregir” agrega el mensaje a la intención correcta, solo para ese tipo de número.</span>
        {rows.length === 0 ? <p className="muted small">No hay desacuerdos en este período.</p> : (
          <div className="bot-scroll bot-log">
            <table className="bot-table">
              <thead><tr><th>Hora</th><th>Cliente</th><th>Mensaje</th><th>El bot</th><th>El equipo</th><th /></tr></thead>
              <tbody>
                {rows.map((d) => (
                  <tr key={d.id}>
                    <td className="time">{when(d.created_at)}</td>
                    <td><button className="ghost small" onClick={() => onOpenChat(d.conversation_id)}>{contactName(d.contact)}</button></td>
                    <td className="bot-message">{d.text}</td>
                    <td title={d.would_reply || undefined}>
                      {intentLabel(d.intent)}{d.corrected_to && <span className="sale-note small"> → {intentLabel(d.corrected_to)}</span>}
                    </td>
                    <td className="bot-message">{d.gave_alias && <strong>Entregó el alias. </strong>}{d.response}</td>
                    <td><Correct text={d.text} faqs={faqs} onSave={(intent, faqId) => api.correctLearningLog(d.id, intent, faqId)} onDone={() => { run(Promise.resolve()); onChanged(); }} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <History job={state.history} retention={state.retention_days} onChange={run} />

      <details>
        <summary>Ajustes y datos</summary>
        <div className="learn-settings">
          <NumberField label="Días que se guardan los registros" value={state.retention_days} max={730} onSave={(retention_days) => save({ retention_days })} />
          <NumberField label="Listo para encender: % de coincidencia" value={state.ready_percent} max={100} onSave={(ready_percent) => save({ ready_percent })} />
          <NumberField label="Listo para encender: conversaciones" value={state.ready_conversations} max={100_000} onSave={(ready_conversations) => save({ ready_conversations })} />
          <button className="danger" onClick={wipe}>Borrar datos de aprendizaje</button>
        </div>
      </details>
    </section>
  );
}
