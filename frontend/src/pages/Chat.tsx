import { FormEvent, KeyboardEvent, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "../api";
import { useRealtime } from "../hooks/useRealtime";
import type { Conversation, FxRate, Message, NumberKind, Stage, User, WaNumber } from "../types";
import { Avatar, Icon, NumberTag } from "../components";
import { NUMBER_KINDS, contactName, formatTime } from "../util";
import { setActiveConversation } from "../notifications";

const needsAttention = (c: Conversation) => c.needs_human || c.receipt_pending;

const MAX_COMPOSER_LINES = 6;

/** En celular/tablet (pantalla táctil) Enter hace salto de línea y se envía con el botón. */
function isTouchDevice() {
  try {
    return typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;
  } catch {
    return false;
  }
}

/** La caja crece con el texto: arranca en 1 línea y hasta 6; después scroll interno. */
function autosize(el: HTMLTextAreaElement | null) {
  if (!el) return;
  const css = getComputedStyle(el);
  const line = parseFloat(css.lineHeight) || 21;
  const extra = (parseFloat(css.paddingTop) || 0) + (parseFloat(css.paddingBottom) || 0)
    + (parseFloat(css.borderTopWidth) || 0) + (parseFloat(css.borderBottomWidth) || 0);
  const max = line * MAX_COMPOSER_LINES + extra;
  el.style.height = "auto";
  const wanted = el.scrollHeight + (parseFloat(css.borderTopWidth) || 0) + (parseFloat(css.borderBottomWidth) || 0);
  if (wanted <= extra) {
    el.style.height = ""; // sin medidas reales (tests): queda la altura de 1 línea del CSS
    return;
  }
  el.style.height = `${Math.min(wanted, max)}px`;
  el.style.overflowY = wanted > max ? "auto" : "hidden";
}

function Ticks({ ack }: { ack: number }) {
  if (ack < 1) return <span className="ticks">…</span>;
  return <span className={ack >= 3 ? "ticks read" : "ticks"}>{ack >= 2 ? "✓✓" : "✓"}</span>;
}

function MessageMedia({ message }: { message: Message }) {
  const box = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const mime = message.media_mimetype ?? "";
  const kind = /^image\/(jpeg|png|gif|webp)$/.test(mime) ? "image"
    : mime.startsWith("video/") ? "video"
    : mime.startsWith("audio/") ? "audio"
    : mime === "" ? "image" // mensajes viejos sin tipo guardado: casi siempre son fotos
    : "file";

  // Se baja recién cuando el mensaje entra en pantalla (no todas las fotos del chat de golpe)
  useEffect(() => {
    const el = box.current;
    if (!el || visible) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) setVisible(true);
    }, { rootMargin: "300px" });
    observer.observe(el);
    return () => observer.disconnect();
  }, [visible]);

  useEffect(() => {
    if (!visible || kind === "file") return;
    let alive = true;
    api
      .mediaUrl(message.conversation_id, message.id)
      .then((u) => alive && setUrl(u))
      .catch(() => alive && setFailed(true));
    return () => { alive = false; };
  }, [visible, kind, message.conversation_id, message.id]);

  const download = () => {
    api
      .mediaUrl(message.conversation_id, message.id)
      .then((u) => {
        const a = document.createElement("a");
        a.href = u;
        a.download = `archivo-${message.id}`;
        a.click();
      })
      .catch(() => setFailed(true));
  };

  let content;
  if (failed) content = <span className="media-missing">{kind === "image" ? "Imagen no disponible" : "Archivo no disponible"}</span>;
  else if (kind === "file") content = <button type="button" className="ghost media-file" onClick={download}>Descargar archivo</button>;
  else if (!url) content = <span className="media-loading">Cargando {kind === "image" ? "imagen" : kind}…</span>;
  else if (kind === "image")
    content = (
      <a href={url} target="_blank" rel="noreferrer" title="Ver en tamaño completo">
        <img src={url} alt="Imagen recibida" onError={() => setFailed(true)} />
      </a>
    );
  else if (kind === "video") content = <video src={url} controls preload="metadata" />;
  else content = <audio src={url} controls preload="metadata" />;

  return <div ref={box} className="media">{content}</div>;
}

export default function Chat({ user, initialConversationId, openNonce = 0 }: { user: User; initialConversationId: number | null; openNonce?: number }) {
  const [numbers, setNumbers] = useState<WaNumber[]>([]);
  const [stages, setStages] = useState<Stage[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [numberFilter, setNumberFilter] = useState<number | "">("");
  const [kindFilter, setKindFilter] = useState<NumberKind | "">("");
  const [onlyAttention, setOnlyAttention] = useState(false);
  const [attentionIds, setAttentionIds] = useState<ReadonlySet<number>>(new Set());
  const [onlyMine, setOnlyMine] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(initialConversationId);
  const [messages, setMessages] = useState<Message[]>([]);
  const [text, setText] = useState("");
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);
  const bottom = useRef<HTMLDivElement>(null);
  const composer = useRef<HTMLTextAreaElement>(null);
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const filterRef = useRef(numberFilter);
  filterRef.current = numberFilter;
  const kindRef = useRef(kindFilter);
  kindRef.current = kindFilter;
  const numbersRef = useRef(numbers);
  numbersRef.current = numbers;

  // Una notificación del navegador pidió abrir una conversación con el chat ya abierto
  useEffect(() => {
    if (openNonce > 0 && initialConversationId !== null) setSelectedId(initialConversationId);
  }, [openNonce, initialConversationId]);

  // Las notificaciones no avisan de la conversación que estás mirando
  useEffect(() => {
    setActiveConversation(selectedId);
    return () => setActiveConversation(null);
  }, [selectedId]);

  useEffect(() => {
    api.numbers().then(setNumbers).catch(() => undefined);
    api.stages().then(setStages).catch(() => undefined);
    api.users().then(setUsers).catch(() => undefined);
  }, []);

  const loadConversations = useCallback(() => {
    api
      .conversations({ number_id: numberFilter === "" ? undefined : numberFilter, number_kind: kindFilter || undefined, needs_attention: onlyAttention || undefined, assigned_to: onlyMine ? user.id : undefined })
      .then(setConversations)
      .catch((e) => setError(e.message));
  }, [numberFilter, kindFilter, onlyAttention, onlyMine, user.id]);

  useEffect(loadConversations, [loadConversations]);

  // Contador de "Necesitan atención": todas las conversaciones, sin importar los filtros
  useEffect(() => {
    api.conversations({ needs_attention: true, limit: 200 })
      .then((rows) => setAttentionIds(new Set(rows.filter(needsAttention).map((c) => c.id))))
      .catch(() => undefined);
  }, []);
  const trackAttention = useCallback((c: Conversation) => {
    setAttentionIds((prev) => {
      if (prev.has(c.id) === needsAttention(c)) return prev;
      const next = new Set(prev);
      if (needsAttention(c)) next.add(c.id);
      else next.delete(c.id);
      return next;
    });
  }, []);

  /** Reemplaza una conversación de la lista con lo que devolvió el servidor. */
  const applyConversation = useCallback((c: Conversation) => {
    setConversations((prev) => prev.map((x) => (x.id === c.id ? c : x)));
    trackAttention(c);
  }, [trackAttention]);

  useEffect(() => {
    if (selectedId === null) {
      setMessages([]);
      return;
    }
    api.messages(selectedId).then(setMessages).catch((e) => setError(e.message));
    api.markRead(selectedId).catch(() => undefined);
    setConversations((prev) => prev.map((c) => (c.id === selectedId ? { ...c, unread_count: 0 } : c)));
  }, [selectedId]);

  useEffect(() => {
    // Bloque sin return: scrollIntoView puede devolver una Promise y React la tomaría como función de limpieza.
    bottom.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useRealtime((event) => {
    if (event.type === "message" || event.type === "attention") trackAttention(event.conversation);
    if (event.type === "attention") {
      const conv = event.conversation;
      const kind = kindRef.current;
      const filter = filterRef.current;
      const visible = (kind === "" || numbersRef.current.find((n) => n.id === conv.number_id)?.kind === kind)
        && (filter === "" || conv.number_id === filter);
      setConversations((prev) => {
        const known = prev.some((c) => c.id === conv.id);
        if (known) return prev.map((c) => (c.id === conv.id ? { ...conv, unread_count: c.unread_count } : c));
        return visible ? [conv, ...prev] : prev;
      });
    } else if (event.type === "message") {
      const conv = event.conversation;
      const filter = filterRef.current;
      const kind = kindRef.current;
      const kindOk = kind === "" || numbersRef.current.find((n) => n.id === conv.number_id)?.kind === kind;
      if (kindOk && (filter === "" || conv.number_id === filter)) {
        const isOpen = selectedRef.current === conv.id;
        const updated = isOpen ? { ...conv, unread_count: 0 } : conv;
        setConversations((prev) => [updated, ...prev.filter((c) => c.id !== conv.id)]);
      }
      if (selectedRef.current === conv.id) {
        setMessages((prev) => (prev.some((m) => m.id === event.message.id) ? prev : [...prev, event.message]));
        if (event.message.direction === "in") api.markRead(conv.id).catch(() => undefined);
      }
    } else if (event.type === "conversation") {
      applyConversation(event.conversation);
    } else if (event.type === "session") {
      setNumbers((prev) => prev.map((n) => (n.id === event.number_id ? { ...n, status: event.status } : n)));
    } else if (event.type === "ack") {
      setMessages((prev) => prev.map((m) => (m.id === event.message_id ? { ...m, ack: event.ack } : m)));
    }
  });

  // Con el filtro puesto se sigue viendo la conversación abierta aunque ya se haya resuelto
  const shown = onlyAttention ? conversations.filter((c) => needsAttention(c) || c.id === selectedId) : conversations;
  const selected = conversations.find((c) => c.id === selectedId) ?? null;
  const numberOf = (c: Conversation) => numbers.find((n) => n.id === c.number_id);
  const selectedNumber = selected ? numberOf(selected) : undefined;

  const hasSelection = selected !== null;
  // Al cambiar de conversación el cursor queda en la caja de escribir
  useEffect(() => {
    if (hasSelection) composer.current?.focus();
  }, [selectedId, hasSelection]);

  useLayoutEffect(() => autosize(composer.current), [text, hasSelection]);

  const send = async (e?: FormEvent) => {
    e?.preventDefault();
    const raw = text;
    if (!selected || !raw.trim() || sending) return;
    setSending(true);
    setError("");
    try {
      // Los saltos de línea internos se mandan tal cual; solo se quitan espacios de los bordes
      const message = await api.sendMessage(selected.id, raw.trim());
      setMessages((prev) => (prev.some((m) => m.id === message.id) ? prev : [...prev, message]));
      // Si se siguió escribiendo mientras se enviaba, se conserva lo nuevo
      setText((current) => (current.startsWith(raw) ? current.slice(raw.length).replace(/^\n/, "") : current));
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo enviar"); // el texto no se borra
    } finally {
      setSending(false);
      composer.current?.focus();
    }
  };

  const onComposerKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || isTouchDevice()) return;
    e.preventDefault(); // en computadora Enter envía; Shift+Enter hace salto de línea
    void send();
  };

  const [saleValue, setSaleValue] = useState("");
  const [saleNote, setSaleNote] = useState("");
  const [fx, setFx] = useState<FxRate | null>(null);
  const [fxError, setFxError] = useState("");

  // El backend la cachea 30 min: pedirla al abrir cada chat no castiga a la API del dólar
  useEffect(() => {
    if (selectedId === null) return;
    api
      .usdBlue()
      .then((r) => { setFx(r); setFxError(""); })
      .catch((err) => { setFx(null); setFxError(err.message); });
  }, [selectedId]);

  const parseSale = (raw: string) => (raw.trim() === "" ? null : Number(raw.replace(",", ".")));
  const saleAmount = parseSale(saleValue);
  const ars = (n: number) => n.toLocaleString("es-AR", { maximumFractionDigits: 2 });
  const usd = (n: number) => n.toLocaleString("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  let fxPreview = "";
  if (saleAmount !== null && !Number.isNaN(saleAmount) && saleAmount > 0) {
    if (fx?.enabled) {
      const converted = Math.round((saleAmount / fx.rate) * 100) / 100;
      fxPreview = `≈ US$ ${usd(converted)} a $${ars(fx.rate)} (blue${fx.source === "fallback" ? ", cotización de respaldo" : ""})`;
    } else if (fxError) {
      fxPreview = "Sin cotización del dólar: la venta se registra pero no se enviará a Meta.";
    }
  }

  const markSale = () => {
    if (!selected) return;
    const value = parseSale(saleValue);
    if (value !== null && (Number.isNaN(value) || value < 0)) {
      setError("El monto no es válido");
      return;
    }
    api
      .markSale(selected.id, value)
      .then((c) => {
        applyConversation(c);
        setSaleValue("");
        setSaleNote("Venta registrada y enviada a Meta.");
      })
      .catch((err) => setError(err.message));
  };

  const change = (changes: Parameters<typeof api.updateConversation>[1]) => {
    if (!selected) return;
    api
      .updateConversation(selected.id, changes)
      .then(applyConversation)
      .catch((err) => setError(err.message));
  };

  const botAction = (action: (id: number) => Promise<Conversation>) => {
    if (selected) action(selected.id).then(applyConversation).catch((err) => setError(err.message));
  };

  return (
    <div className={selected ? "chat has-selection" : "chat"}>
      <aside className="list">
        <div className="filters">
          <div className="segmented" role="group" aria-label="Tipo de número">
            {[{ kind: "" as const, short: "Todos" }, ...NUMBER_KINDS].map((k) => (
              <button
                key={k.kind}
                type="button"
                className={kindFilter === k.kind ? "on" : ""}
                aria-pressed={kindFilter === k.kind}
                onClick={() => {
                  setKindFilter(k.kind);
                  setNumberFilter("");
                }}
              >
                {k.short}
              </button>
            ))}
          </div>
          <select value={numberFilter} onChange={(e) => setNumberFilter(e.target.value === "" ? "" : Number(e.target.value))}>
            <option value="">Todos los números</option>
            {numbers.filter((n) => n.status !== "DELETED" && (kindFilter === "" || n.kind === kindFilter)).map((n) => (
              <option key={n.id} value={n.id}>{n.label}</option>
            ))}
          </select>
          <button
            type="button"
            className={onlyAttention ? "attention-filter on" : "attention-filter"}
            aria-pressed={onlyAttention}
            onClick={() => setOnlyAttention((v) => !v)}
          >
            Necesitan atención {attentionIds.size > 0 && <span className="badge">{attentionIds.size}</span>}
          </button>
          <label className="check">
            <input type="checkbox" checked={onlyMine} onChange={(e) => setOnlyMine(e.target.checked)} /> Solo mías
          </label>
        </div>
        <div className="items">
          {shown.length === 0 && onlyAttention && <div className="empty"><strong>Nada pendiente</strong><span>Ninguna conversación necesita atención.</span></div>}
          {shown.length === 0 && !onlyAttention && (
            <div className="empty">
              <strong>Todavía no hay conversaciones</strong>
              <span>Cuando alguien escriba a uno de tus números conectados, el chat aparece acá.</span>
            </div>
          )}
          {shown.map((c) => (
            <button key={c.id} className={c.id === selectedId ? "item active" : "item"} onClick={() => setSelectedId(c.id)}>
              <Avatar name={contactName(c.contact)} numberId={c.number_id} />
              <div className="item-body">
                <div className="row">
                  <strong>{contactName(c.contact)}</strong>
                  <span className="muted small time">{formatTime(c.last_message_at)}</span>
                </div>
                <div className="row">
                  <span className="preview">{c.last_message_preview}</span>
                  {c.unread_count > 0 && <span className="badge">{c.unread_count}</span>}
                </div>
                <div className="tags">
                  <NumberTag id={c.number_id} label={numberOf(c)?.label ?? "—"} />
                  {c.receipt_pending && <span className="tag receipt">Comprobante</span>}
                  {c.needs_human && <span className="tag human">Necesita humano</span>}
                </div>
              </div>
            </button>
          ))}
        </div>
      </aside>

      <section className="thread">
        {!selected ? (
          <div className="empty big">
            <strong>Elegí una conversación</strong>
            <span>Los chats de todos tus números están en la lista de la izquierda.</span>
          </div>
        ) : (
          <>
            <div className="thread-head">
              <button className="back ghost" onClick={() => setSelectedId(null)} aria-label="Volver a la lista"><Icon name="back" /></button>
              <Avatar name={contactName(selected.contact)} numberId={selected.number_id} size={42} />
              <div className="head-text">
                <strong>{contactName(selected.contact)}</strong>
                <span className="muted small">{selected.contact.phone ? `+${selected.contact.phone}` : selected.contact.chat_id}</span>
                {selected.alias_sent && (
                  <span className="muted small">
                    Alias entregado: <strong className="alias">{selected.alias_sent}</strong> · turno {selected.alias_shift} · {formatTime(selected.alias_sent_at)}
                  </span>
                )}
              </div>
              {selectedNumber?.bot_enabled && (selected.bot_active
                ? <span className="tag bot">Bot activo</span>
                : <button type="button" className="ghost small" onClick={() => botAction(api.reactivateBot)}>Reactivar bot</button>)}
              <NumberTag id={selected.number_id} label={selectedNumber?.label ?? "—"} />
            </div>
            <div className="messages">
              {messages.map((m) => (
                <div key={m.id} className={m.direction === "out" ? "bubble out" : "bubble in"}>
                  {m.has_media && <MessageMedia message={m} />}
                  {m.body}
                  <span className="meta">
                    {m.is_bot && "Bot · "}{formatTime(m.created_at)} {m.direction === "out" && <Ticks ack={m.ack} />}
                  </span>
                </div>
              ))}
              <div ref={bottom} />
            </div>
            {error && <div className="error pad">{error}</div>}
            {selectedNumber && selectedNumber.status !== "WORKING" && (
              <div className="warn pad">Este número no está conectado ({selectedNumber.status}). No se puede responder hasta reconectarlo en “Números”.</div>
            )}
            <form className="composer" onSubmit={send}>
              <textarea
                ref={composer}
                rows={1}
                value={text}
                onChange={(e) => setText(e.target.value)}
                onKeyDown={onComposerKey}
                placeholder="Escribí un mensaje…"
                aria-label="Mensaje"
              />
              <button
                type="submit"
                className="primary"
                disabled={sending || !text.trim()}
                // El textarea no pierde el foco al tocar Enviar: en el celular el teclado no se cierra
                onMouseDown={(e) => e.preventDefault()}
                onPointerDown={(e) => e.preventDefault()}
              >
                Enviar
              </button>
            </form>
          </>
        )}
      </section>

      <aside className="details">
        {selected && (
          <>
            <div className="who-card">
              <Avatar name={contactName(selected.contact)} numberId={selected.number_id} size={56} />
              <h3>{contactName(selected.contact)}</h3>
              <NumberTag id={selected.number_id} label={selectedNumber?.label ?? "—"} />
            </div>
            {needsAttention(selected) && (
              <div className="attention-box">
                <strong>{selected.receipt_pending ? "Mandó un comprobante" : "Necesita una persona"}</strong>
                <span className="small">{selected.receipt_pending ? "Revisalo y marcá la venta. El bot nunca confirma pagos." : "El bot no pudo seguir esta conversación."}</span>
                <button className="ghost" onClick={() => botAction(api.markAttended)}>Marcar como atendido</button>
              </div>
            )}
            <label>Etapa</label>
            <select value={selected.stage_id ?? ""} onChange={(e) => change({ stage_id: e.target.value === "" ? null : Number(e.target.value) })}>
              <option value="">Sin etapa</option>
              {stages.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            <label>Asignado a</label>
            <select value={selected.assigned_to ?? ""} onChange={(e) => change({ assigned_to: e.target.value === "" ? null : Number(e.target.value) })}>
              <option value="">Sin asignar</option>
              {users.map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
            </select>
            {selected.campaign && (
              <>
                <label>Campaña</label>
                <p className="small">{selected.campaign}</p>
              </>
            )}
            <div className="sale-box">
            <label>Venta</label>
            <input
              type="text"
              inputMode="decimal"
              placeholder="Monto (opcional)"
              value={saleValue}
              onChange={(e) => { setSaleValue(e.target.value); setSaleNote(""); }}
            />
            {fxPreview && <p className="fx-preview small">{fxPreview}</p>}
            <button onClick={markSale}>Marcar como venta</button>
            {saleNote && <p className="sale-note small">{saleNote}</p>}
            </div>
            <label>Estado</label>
            <button className="ghost" onClick={() => change({ status: selected.status === "open" ? "closed" : "open" })}>
              {selected.status === "open" ? "Cerrar conversación" : "Reabrir conversación"}
            </button>
          </>
        )}
      </aside>
    </div>
  );
}
