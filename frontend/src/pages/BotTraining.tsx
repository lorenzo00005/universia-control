import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { BotDecision, BotFaq, BotInstructions, BotPhrase, BotTestResult, NumberKind, Scope } from "../types";
import { contactName } from "../util";
import BotLearning from "./BotLearning";

const INTENTS: { id: string; label: string }[] = [
  { id: "pide_alias", label: "Pide el alias" },
  { id: "comprobante", label: "Comprobante" },
  { id: "saludo", label: "Saludo" },
  { id: "agradecimiento", label: "Agradece o confirma" },
  { id: "reclamo", label: "Reclamo (pasa a una persona)" },
  { id: "otra_cosa", label: "Otra cosa" },
];
export const SCOPES: { id: Scope; label: string }[] = [
  { id: "todos", label: "Todos los números" },
  { id: "publicidad", label: "Solo publicidad" },
  { id: "principal", label: "Solo principales" },
];
export function ScopeSelect({ value, label, onChange }: { value: Scope; label: string; onChange: (s: Scope) => void }) {
  return (
    <select className="bot-scope" value={value} aria-label={label} onChange={(e) => onChange(e.target.value as Scope)}>
      {SCOPES.map((s) => <option key={s.id} value={s.id}>{s.label}</option>)}
    </select>
  );
}
export const intentLabel = (id: string) => (id === "faq" ? "Pregunta frecuente" : INTENTS.find((i) => i.id === id)?.label ?? id);
const SOURCE_LABEL: Record<string, string> = { regla: "Regla", ia: "IA", nada: "Nada" };
const DECISIONS_REFRESH_MS = 10_000;

export const errText = (e: unknown) => (e instanceof Error ? e.message : "Error");
const count = (text: string) => [...text].length; // como lo cuenta el servidor: un emoji es uno
export const when = (iso: string) => new Date(iso).toLocaleString("es-AR", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
export const percent = (n: number | null) => (n === null ? "—" : `${Math.round(n * 100)}%`);

export type Note = { ok: boolean; text: string } | null;
export const Status = ({ note }: { note: Note }) =>
  note && <span role="status" className={note.ok ? "sale-note small" : "error"}>{note.text}</span>;

// ---------- instrucciones ----------

export function Instructions({ aiEnabled }: { aiEnabled: boolean }) {
  const [data, setData] = useState<BotInstructions | null>(null);
  const [text, setText] = useState("");
  const [note, setNote] = useState<Note>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.botInstructions().then((d) => { setData(d); setText(d.text); }).catch((e) => setNote({ ok: false, text: errText(e) }));
  }, []);

  const run = async (action: () => Promise<BotInstructions>, done: string) => {
    setBusy(true);
    try {
      const saved = await action();
      setData(saved);
      setText(saved.text);
      setNote({ ok: true, text: done });
    } catch (e) {
      setNote({ ok: false, text: errText(e) });
    } finally {
      setBusy(false);
    }
  };
  const upload = async (picked: File | undefined) => {
    if (!picked) return;
    try {
      setText(await api.readBotInstructionsFile(picked));
      setNote({ ok: true, text: `Se cargó ${picked.name}. Revisalo y guardá.` });
    } catch (e) {
      setNote({ ok: false, text: errText(e) });
    } finally {
      if (file.current) file.current.value = "";
    }
  };
  const restore = (id: number) => {
    if (data && text !== data.text && !window.confirm("Hay cambios sin guardar. ¿Restaurar igual?")) return;
    run(() => api.restoreBotInstructions(id), "Versión restaurada");
  };

  const max = data?.max_chars ?? 20_000;
  const used = count(text);
  return (
    <section className="card" aria-label="Instrucciones">
      <div>
        <h3>Instrucciones y contexto del negocio</h3>
        <span className="muted small">
          Ayuda a la IA a entender a tus clientes. La IA solo clasifica: nunca escribe lo que recibe el cliente.
          Este texto se manda completo en cada consulta de IA, así que cuanto más largo, más cuesta.
          {!aiEnabled && " Ahora no se usa: no hay una IA configurada (BOT_AI_PROVIDER en el .env)."}
        </span>
      </div>
      <textarea
        rows={8} value={text} aria-label="Instrucciones y contexto del negocio"
        placeholder="Qué vendés, cómo hablan tus clientes, qué palabras usan…"
        onChange={(e) => { setText(e.target.value); setNote(null); }}
      />
      <span className={used > max ? "error" : "muted small time"} aria-label="Caracteres usados">
        {used.toLocaleString("es-AR")} / {max.toLocaleString("es-AR")} caracteres
      </span>
      <div className="actions">
        <button className="primary" disabled={busy || !data || used > max || text === data.text} onClick={() => run(() => api.saveBotInstructions(text), "Instrucciones guardadas")}>
          Guardar instrucciones
        </button>
        <button disabled={!data} onClick={() => file.current?.click()}>Subir .txt o .md</button>
        <input ref={file} type="file" accept=".txt,.md" hidden aria-label="Archivo de instrucciones" onChange={(e) => upload(e.target.files?.[0])} />
        <Status note={note} />
      </div>
      {data && data.versions.length > 0 && (
        <details>
          <summary>Versiones anteriores ({data.versions.length})</summary>
          <ul className="bot-versions">
            {data.versions.map((v, i) => (
              <li key={v.id}>
                <span className="small">
                  <strong>{when(v.created_at)}</strong>{v.author && ` · ${v.author}`} · {v.chars.toLocaleString("es-AR")} caracteres
                  <span className="muted bot-cut">{v.preview || "(vacías)"}</span>
                </span>
                {i === 0 ? <span className="muted small">Actual</span> : <button className="small" disabled={busy} onClick={() => restore(v.id)}>Restaurar</button>}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

// ---------- preguntas frecuentes ----------

type FaqDraft = Omit<BotFaq, "id" | "examples"> & { examples: string };
const toDraft = (f: BotFaq): FaqDraft => ({ title: f.title, answer: f.answer, active: f.active, examples: f.examples.join("\n"), scope: f.scope });
const EMPTY: FaqDraft = { title: "", examples: "", answer: "", active: true };

function FaqRow({ faq, onSave, onDelete }: { faq: BotFaq | null; onSave: (f: Omit<BotFaq, "id">) => Promise<unknown>; onDelete: () => Promise<unknown> | void }) {
  const [draft, setDraft] = useState<FaqDraft | null>(null); // null: sin cambios, se ve lo guardado
  const [error, setError] = useState("");
  const value = draft ?? (faq ? toDraft(faq) : EMPTY);
  const name = faq?.title ?? "nueva";
  const edit = (changes: Partial<FaqDraft>) => { setError(""); setDraft({ ...value, ...changes }); };
  const save = () =>
    onSave({ ...value, examples: value.examples.split("\n").filter((e) => e.trim()) })
      .then(() => setDraft(null)).catch((e) => setError(errText(e)));
  const remove = () => {
    if (faq && !window.confirm(`¿Eliminar "${faq.title}"?`)) return;
    Promise.resolve(onDelete()).catch((e) => setError(errText(e)));
  };
  return (
    <tr>
      <td>
        <input value={value.title} maxLength={120} placeholder="Horarios" aria-label={`Título ${name}`} onChange={(e) => edit({ title: e.target.value })} />
        <ScopeSelect value={value.scope ?? "todos"} label={`Vale para ${name}`} onChange={(scope) => edit({ scope })} />
      </td>
      <td><textarea rows={3} value={value.examples} placeholder={"Un ejemplo por línea\na qué hora abren"} aria-label={`Ejemplos ${name}`} onChange={(e) => edit({ examples: e.target.value })} /></td>
      <td>
        <textarea rows={3} value={value.answer} maxLength={2000} placeholder="Lo que recibe el cliente, tal cual" aria-label={`Respuesta ${name}`} onChange={(e) => edit({ answer: e.target.value })} />
        {error && <div className="error">{error}</div>}
      </td>
      <td className="check"><input type="checkbox" checked={value.active} aria-label={`Activa ${name}`} onChange={(e) => edit({ active: e.target.checked })} /></td>
      <td>
        <div className="bot-row-actions">
          <button className="primary small" disabled={!draft || !value.title.trim() || !value.answer.trim()} onClick={save}>Guardar</button>
          <button className="ghost small" onClick={remove}>{faq ? "Eliminar" : "Descartar"}</button>
        </div>
      </td>
    </tr>
  );
}

export function Faqs({ faqs, reload }: { faqs: BotFaq[]; reload: () => Promise<void> }) {
  const [adding, setAdding] = useState(false);
  return (
    <section className="card" aria-label="Preguntas frecuentes">
      <div>
        <h3>Preguntas frecuentes</h3>
        <span className="muted small">La respuesta se manda exactamente como la escribís. Los ejemplos también funcionan sin IA.</span>
      </div>
      {(faqs.length > 0 || adding) && (
        <div className="bot-scroll">
          <table className="bot-table bot-faqs">
            <thead><tr><th>Título</th><th>Ejemplos de preguntas</th><th>Respuesta al cliente</th><th>Activa</th><th /></tr></thead>
            <tbody>
              {faqs.map((f) => (
                <FaqRow key={f.id} faq={f} onSave={(v) => api.updateBotFaq(f.id, v).then(reload)} onDelete={() => api.deleteBotFaq(f.id).then(reload)} />
              ))}
              {adding && (
                <FaqRow key="nueva" faq={null} onSave={(v) => api.createBotFaq(v).then(reload).then(() => setAdding(false))} onDelete={() => setAdding(false)} />
              )}
            </tbody>
          </table>
        </div>
      )}
      {faqs.length === 0 && !adding && <p className="muted small">Todavía no hay preguntas frecuentes.</p>}
      <div className="actions"><button disabled={adding} onClick={() => setAdding(true)}>Agregar pregunta</button></div>
    </section>
  );
}

// ---------- frases por intención ----------

export function Phrases({ phrases, reload }: { phrases: BotPhrase[]; reload: () => Promise<void> }) {
  const [intent, setIntent] = useState("pide_alias");
  const [text, setText] = useState("");
  const [scope, setScope] = useState<Scope>("todos");
  const [note, setNote] = useState<Note>(null);
  const shown = phrases.filter((p) => p.intent === intent);
  const run = (action: Promise<unknown>, done: string) =>
    action.then(reload).then(() => setNote({ ok: true, text: done })).catch((e) => setNote({ ok: false, text: errText(e) }));
  const add = (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    run(api.addBotPhrase(intent, text.trim(), scope === "todos" ? undefined : scope).then(() => setText("")), "Frase agregada");
  };
  return (
    <section className="card" aria-label="Frases por intención">
      <div>
        <h3>Frases por intención</h3>
        <span className="muted small">
          No importan mayúsculas, tildes ni errores de tipeo. Tocá una frase para pausarla. Los pagos hechos, los reclamos y
          las negaciones (“no tengo alias”) se reconocen además con reglas propias.
        </span>
      </div>
      <select value={intent} aria-label="Intención" onChange={(e) => { setIntent(e.target.value); setNote(null); }}>
        {INTENTS.map((i) => <option key={i.id} value={i.id}>{i.label} ({phrases.filter((p) => p.intent === i.id).length})</option>)}
      </select>
      <div className="bot-phrases">
        {shown.length === 0 && <span className="muted small">No hay frases en esta intención.</span>}
        {shown.map((p) => (
          <span key={p.id} className={p.active ? "bot-phrase" : "bot-phrase off"}>
            <button aria-pressed={p.active} title={p.active ? "Pausar" : "Activar"} onClick={() => run(api.updateBotPhrase(p.id, !p.active), p.active ? "Frase pausada" : "Frase activada")}>{p.phrase}{p.scope && p.scope !== "todos" && <em> · {p.scope}</em>}</button>
            <button aria-label={`Quitar ${p.phrase}`} onClick={() => run(api.deleteBotPhrase(p.id), "Frase quitada")}>×</button>
          </span>
        ))}
      </div>
      <form className="bot-add" onSubmit={add}>
        <input value={text} maxLength={300} placeholder="Nueva frase" aria-label="Nueva frase" onChange={(e) => { setText(e.target.value); setNote(null); }} />
        <ScopeSelect value={scope} label="La frase vale para" onChange={setScope} />
        <button disabled={!text.trim()}>Agregar</button>
      </form>
      <Status note={note} />
    </section>
  );
}

// ---------- probar ----------

export function Tester() {
  const [text, setText] = useState("");
  const [kind, setKind] = useState<NumberKind | "">("");
  const [result, setResult] = useState<BotTestResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const test = async () => {
    setBusy(true);
    setError("");
    try {
      setResult(await api.testBot(text.split("\n").filter((m) => m.trim()), kind || undefined));
    } catch (e) {
      setResult(null);
      setError(errText(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="card" aria-label="Probar">
      <div>
        <h3>Probar</h3>
        <span className="muted small">Escribí como si fueras un cliente nuevo, un mensaje por línea. Es una simulación: no manda nada por WhatsApp ni toca conversaciones.</span>
      </div>
      <textarea rows={3} value={text} placeholder={"hola\nme pasas\nalias"} aria-label="Mensajes de prueba" onChange={(e) => setText(e.target.value)} />
      <div className="actions">
        <button className="primary" disabled={busy || !text.trim()} onClick={test}>{busy ? "Probando…" : "Probar"}</button>
        <select className="bot-scope" value={kind} aria-label="Le escribe a" onChange={(e) => setKind(e.target.value as NumberKind | "")}>
          <option value="">Cualquier número</option>
          <option value="publicidad">Un número de publicidad</option>
          <option value="principal">Un número principal</option>
        </select>
      </div>
      {error && <div className="error">{error}</div>}
      {result && (
        <div className="bot-result" role="status">
          <dl>
            <dt>Texto normalizado</dt><dd><code>{result.normalized || "(vacío)"}</code></dd>
            <dt>Intención</dt><dd><strong>{intentLabel(result.intent)}</strong>{result.faq_title && `: ${result.faq_title}`}</dd>
            <dt>Decidió</dt><dd>{SOURCE_LABEL[result.source] ?? result.source} · {result.reason} · confianza {percent(result.confidence)}</dd>
          </dl>
          {result.replies.map((r, i) => <div key={i} className="bubble out">{r}</div>)}
          {result.hand_off && <p className="small">Pasa a una persona: {result.hand_off}.</p>}
          {result.receipt && <p className="small">Marca el chat como Comprobante y avisa a una persona.</p>}
          {result.replies.length === 0 && !result.hand_off && <p className="small">No contesta: {result.note || "no hace falta"}.</p>}
        </div>
      )}
    </section>
  );
}

// ---------- registro ----------

export function Correct({ text, faqs, onSave, onDone }: {
  text: string; faqs: BotFaq[]; onSave: (intent: string, faqId: number | null) => Promise<unknown>; onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [choice, setChoice] = useState("");
  const [error, setError] = useState("");
  if (!text) return null; // audio, imagen: no hay frase para agregar
  if (!open) return <button className="small" onClick={() => setOpen(true)}>Corregir</button>;
  const save = () => {
    const [intent, faqId] = choice.split(":");
    onSave(intent, faqId ? Number(faqId) : null)
      .then(() => { setOpen(false); onDone(); }).catch((e) => setError(errText(e)));
  };
  return (
    <div className="bot-row-actions">
      <select value={choice} aria-label="Intención correcta" onChange={(e) => setChoice(e.target.value)}>
        <option value="" disabled>Era…</option>
        {INTENTS.map((i) => <option key={i.id} value={i.id}>{i.label}</option>)}
        {faqs.map((f) => <option key={f.id} value={`faq:${f.id}`}>Pregunta: {f.title}</option>)}
      </select>
      <button className="primary small" disabled={!choice} onClick={save}>Guardar corrección</button>
      <button className="ghost small" onClick={() => setOpen(false)}>Cancelar</button>
      {error && <div className="error">{error}</div>}
    </div>
  );
}

export function Decisions({ faqs, onCorrected, onOpenChat }: { faqs: BotFaq[]; onCorrected: () => void; onOpenChat: (conversationId: number) => void }) {
  const [rows, setRows] = useState<BotDecision[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api.botDecisions().then((r) => { setRows(r); setError(""); }).catch((e) => setError(errText(e)));
  }, []);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, DECISIONS_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);
  return (
    <section className="card" aria-label="Registro de decisiones">
      <div>
        <h3>Registro de decisiones</h3>
        <span className="muted small">Últimos 100. “Corregir” agrega ese mensaje a las frases de la intención correcta (o a los ejemplos de la pregunta frecuente).</span>
      </div>
      {error && <div className="error">{error}</div>}
      {rows.length === 0 ? <p className="muted small">Todavía no hay mensajes procesados.</p> : (
        <div className="bot-scroll bot-log">
          <table className="bot-table">
            <thead><tr><th>Hora</th><th>Cliente</th><th>Mensaje</th><th>Intención</th><th>Origen</th><th>Confianza</th><th /></tr></thead>
            <tbody>
              {rows.map((d) => (
                <tr key={d.id}>
                  <td className="time">{when(d.created_at)}</td>
                  <td><button className="ghost small" onClick={() => onOpenChat(d.conversation_id)}>{contactName(d.contact)}</button></td>
                  <td className="bot-message">{d.text || <span className="muted">({d.reason})</span>}</td>
                  <td>
                    {intentLabel(d.intent)}{d.faq_title && `: ${d.faq_title}`}
                    {d.corrected_to && <span className="sale-note small"> → {intentLabel(d.corrected_to)}</span>}
                  </td>
                  <td title={d.reason}>
                    {SOURCE_LABEL[d.source] ?? d.source}
                    {d.ai_provider && <div className="muted small">{d.ai_provider} · {d.ai_model} · {((d.ai_tokens_in ?? 0) + (d.ai_tokens_out ?? 0)).toLocaleString("es-AR")} tokens</div>}
                  </td>
                  <td className="time">{percent(d.confidence)}</td>
                  <td><Correct text={d.text} faqs={faqs} onSave={(intent, faqId) => api.correctBotDecision(d.id, intent, faqId)} onDone={() => { load(); onCorrected(); }} /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/** Todo lo que le enseña al bot a entender a los clientes. */
export default function BotTraining({ aiEnabled, learning, onOpenChat }: {
  aiEnabled: boolean; learning: Omit<React.ComponentProps<typeof BotLearning>, "faqs" | "onChanged" | "onOpenChat">; onOpenChat: (conversationId: number) => void;
}) {
  const [faqs, setFaqs] = useState<BotFaq[]>([]);
  const [phrases, setPhrases] = useState<BotPhrase[]>([]);
  const [error, setError] = useState("");
  const loadFaqs = useCallback(() => api.botFaqs().then(setFaqs), []);
  const loadPhrases = useCallback(() => api.botPhrases().then(setPhrases), []);
  const reload = useCallback(() => {
    Promise.all([loadFaqs(), loadPhrases()]).then(() => setError("")).catch((e) => setError(errText(e)));
  }, [loadFaqs, loadPhrases]);
  useEffect(reload, [reload]);
  return (
    <>
      {error && <div className="error">{error}</div>}
      <BotLearning {...learning} faqs={faqs} onChanged={reload} onOpenChat={onOpenChat} />
      <Tester />
      <Instructions aiEnabled={aiEnabled} />
      <Faqs faqs={faqs} reload={loadFaqs} />
      <Phrases phrases={phrases} reload={loadPhrases} />
      <Decisions faqs={faqs} onCorrected={reload} onOpenChat={onOpenChat} />
    </>
  );
}
