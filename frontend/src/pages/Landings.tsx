import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import type { Landing, LandingDesign, LandingStats, WaNumber } from "../types";
import { NUMBER_KINDS } from "../util";

type EditorTab = "general" | "meta" | "design" | "stats";

const errText = (e: unknown) => (e instanceof Error ? e.message : "Error inesperado");

/** Link público de una landing: lo arma el servidor (link propio, dominio base o link compartido); si falta, el del panel. */
const linkOf = (l: Landing) => (l.public_url.startsWith("/") ? `${window.location.origin}${l.public_url}` : l.public_url);

function Preview({ load, mode = "desktop", deps }: { load: () => Promise<string>; mode?: "desktop" | "mobile"; deps: unknown[] }) {
  const [html, setHtml] = useState("");
  const [error, setError] = useState("");
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    const timer = setTimeout(() => {
      loadRef.current().then((h) => { setHtml(h); setError(""); }).catch((e) => setError(errText(e)));
    }, 350);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  if (error) return <p className="error">{error}</p>;
  return <iframe className={`lp-frame ${mode}`} title="Vista previa" sandbox="allow-scripts" srcDoc={html} />;
}

/** Estado del link automático (un nodo de Tailscale por landing, lo crea el servicio landing-links). */
function AutoLink({ landing }: { landing: Landing }) {
  const s = landing.link_state;
  if (!s) return null;
  const text: Record<NonNullable<Landing["link_state"]>, string> = {
    online: "Link propio activo",
    needs_login: "Falta aprobar el link en Tailscale (una sola vez)",
    needs_approval: "El link espera que lo apruebes en la consola de Tailscale (Machines)",
    needs_https: "El link está conectado pero no se puede publicar: aprobalo con la misma cuenta de Tailscale del CRM, o activá HTTPS y Funnel en esa red",
    starting: "Creando el link propio…",
    agent_offline: "El servicio de links no está corriendo (landing-links)",
  };
  return (
    <div className={`lp-autolink ${s}`}>
      <span className="dot" aria-hidden="true" />
      <span>{text[s]}</span>
      {s === "needs_login" && landing.link_auth_url && (
        <a className="btn-link" href={landing.link_auth_url} target="_blank" rel="noreferrer">Aprobar link</a>
      )}
    </div>
  );
}

/** Resultado del último guardado, al lado del botón (el aviso de arriba queda fuera de la vista en formularios largos). */
function SaveStatus({ saving, notice, error }: { saving: boolean; notice: string; error: string }) {
  if (saving) return <span className="lp-save-status muted" role="status">Guardando…</span>;
  if (error) return <span className="lp-save-status err" role="alert">{error}</span>;
  if (notice) return <span className="lp-save-status ok" role="status">✓ {notice}</span>;
  return null;
}

function Field({ label, children, hint }: { label: string; children: React.ReactNode; hint?: string }) {
  return (
    <label className="lp-field">
      <span>{label}</span>
      {children}
      {hint && <small className="muted">{hint}</small>}
    </label>
  );
}

function Toggle({ label, checked, onChange }: { label: string; checked: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="check">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      {label}
    </label>
  );
}

function ColorField({ label, value, onChange, allowEmpty }: { label: string; value: string; onChange: (v: string) => void; allowEmpty?: boolean }) {
  return (
    <Field label={label}>
      <span className="lp-color">
        <input type="color" value={value || "#000000"} onChange={(e) => onChange(e.target.value.toUpperCase())} aria-label={label} />
        <input type="text" value={value} maxLength={7} placeholder={allowEmpty ? "igual al principal" : "#RRGGBB"} onChange={(e) => onChange(e.target.value)} />
      </span>
    </Field>
  );
}

function ImageField({ id, kind, label, value, onChange, onError }: {
  id: number; kind: "logo" | "hero" | "background"; label: string; value: string; onChange: (url: string) => void; onError: (m: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const pick = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try { onChange(await api.uploadLandingImage(id, kind, file)); } catch (e) { onError(errText(e)); } finally { setBusy(false); }
  };
  return (
    <div className="lp-image">
      <span className="lp-image-label">{label}</span>
      <div className="lp-image-row">
        {value ? <img src={value} alt="" /> : <div className="lp-image-empty">Sin imagen</div>}
        <label className="lp-upload">
          <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" onChange={(e) => { pick(e.target.files?.[0]); e.target.value = ""; }} hidden />
          <span className="btn">{busy ? "Subiendo…" : value ? "Cambiar" : "Subir"}</span>
        </label>
        {value && <button className="ghost" onClick={() => onChange("")}>Quitar</button>}
      </div>
    </div>
  );
}

function ListField({ label, items, max, onChange, hint }: { label: string; items: string[]; max: number; onChange: (v: string[]) => void; hint?: string }) {
  return (
    <Field label={label} hint={hint ?? "Uno por línea"}>
      <textarea rows={Math.min(Math.max(items.length, 2), 6)} value={items.join("\n")} onChange={(e) => onChange(e.target.value.split("\n").slice(0, max))} />
    </Field>
  );
}

function DesignTab({ landing, design, setDesign, onError }: {
  landing: Landing; design: LandingDesign; setDesign: (d: LandingDesign) => void; onError: (m: string) => void;
}) {
  const [advanced, setAdvanced] = useState(false);
  const set = <K extends keyof LandingDesign>(key: K, value: LandingDesign[K]) => setDesign({ ...design, [key]: value });
  return (
    <div className="lp-form">
      <div className="lp-switch" role="tablist">
        <button className={!advanced ? "on" : ""} onClick={() => setAdvanced(false)}>Básico</button>
        <button className={advanced ? "on" : ""} onClick={() => setAdvanced(true)}>Avanzado</button>
      </div>

      <h3>Textos</h3>
      <Field label="Texto superior"><input value={design.kicker} maxLength={80} onChange={(e) => set("kicker", e.target.value)} /></Field>
      <Field label="Título"><input value={design.title} maxLength={140} onChange={(e) => set("title", e.target.value)} /></Field>
      <Field label="Palabra a resaltar" hint="Tiene que estar escrita igual dentro del título">
        <input value={design.highlight} maxLength={60} onChange={(e) => set("highlight", e.target.value)} />
      </Field>
      <Field label="Subtítulo"><textarea rows={2} value={design.subtitle} maxLength={400} onChange={(e) => set("subtitle", e.target.value)} /></Field>
      <Field label="Texto del botón"><input value={design.cta_text} maxLength={60} onChange={(e) => set("cta_text", e.target.value)} /></Field>
      <Field label="Nota debajo del botón"><input value={design.cta_note} maxLength={120} onChange={(e) => set("cta_note", e.target.value)} /></Field>
      <ListField label="Beneficios" items={design.benefits} max={8} onChange={(v) => set("benefits", v)} />
      <ListField label="Etiquetas" items={design.badges} max={6} onChange={(v) => set("badges", v)} hint="Chips cortos, uno por línea" />

      <h3>Colores</h3>
      <div className="lp-colors">
        <ColorField label="Fondo" value={design.bg_color} onChange={(v) => set("bg_color", v)} />
        <ColorField label="Color principal" value={design.primary_color} onChange={(v) => set("primary_color", v)} />
        <ColorField label="Botón" value={design.button_color} onChange={(v) => set("button_color", v)} />
        <ColorField label="Texto del botón" value={design.button_text_color} onChange={(v) => set("button_text_color", v)} />
        <ColorField label="Texto" value={design.text_color} onChange={(v) => set("text_color", v)} />
        <ColorField label="Texto superior" value={design.kicker_color} onChange={(v) => set("kicker_color", v)} allowEmpty />
      </div>

      <h3>Imágenes</h3>
      <ImageField id={landing.id} kind="logo" label="Logo" value={design.logo_url} onChange={(u) => set("logo_url", u)} onError={onError} />
      <ImageField id={landing.id} kind="hero" label="Imagen principal" value={design.hero_url} onChange={(u) => set("hero_url", u)} onError={onError} />
      <ImageField id={landing.id} kind="background" label="Fondo" value={design.background_url} onChange={(u) => set("background_url", u)} onError={onError} />
      <Field label={`Tamaño del logo: ${design.logo_size}%`}>
        <input type="range" min={40} max={300} value={design.logo_size} onChange={(e) => set("logo_size", Number(e.target.value))} />
      </Field>
      <Field label={`Tamaño de la imagen principal: ${design.hero_size}%`}>
        <input type="range" min={10} max={100} value={design.hero_size} onChange={(e) => set("hero_size", Number(e.target.value))} />
      </Field>
      <Field label={`Oscurecer el fondo: ${design.overlay}%`}>
        <input type="range" min={0} max={90} value={design.overlay} onChange={(e) => set("overlay", Number(e.target.value))} />
      </Field>

      <h3>Opciones</h3>
      <Toggle label="Pedir el nombre antes de abrir WhatsApp" checked={design.ask_name} onChange={(v) => set("ask_name", v)} />
      {design.ask_name && <Field label="Texto del campo"><input value={design.ask_name_label} maxLength={60} onChange={(e) => set("ask_name_label", e.target.value)} /></Field>}
      <Toggle label="Mostrar imagen principal" checked={design.show_hero} onChange={(v) => set("show_hero", v)} />
      <Toggle label="Mostrar beneficios" checked={design.show_benefits} onChange={(v) => set("show_benefits", v)} />
      <Toggle label="Mostrar texto de confianza" checked={design.show_trust} onChange={(v) => set("show_trust", v)} />
      <Toggle label="Mostrar pie de página" checked={design.show_footer} onChange={(v) => set("show_footer", v)} />

      {advanced && (
        <>
          <h3>Textos extra</h3>
          <Field label="Texto de confianza"><textarea rows={2} value={design.trust_text} maxLength={300} onChange={(e) => set("trust_text", e.target.value)} /></Field>
          <Field label="Pie de página"><textarea rows={2} value={design.footer} maxLength={300} onChange={(e) => set("footer", e.target.value)} /></Field>
          <Field label="Alineación">
            <select value={design.align} onChange={(e) => set("align", e.target.value as LandingDesign["align"])}>
              <option value="left">Izquierda</option><option value="center">Centro</option><option value="right">Derecha</option>
            </select>
          </Field>
          <h3>Animaciones</h3>
          <Field label="Botón">
            <select value={design.button_anim} onChange={(e) => set("button_anim", e.target.value as LandingDesign["button_anim"])}>
              <option value="none">Sin animación</option><option value="shine">Brillo</option><option value="pulse">Pulso</option>
            </select>
          </Field>
          <Toggle label="Aurora de fondo" checked={design.aurora} onChange={(v) => set("aurora", v)} />
          <Toggle label="Estrellas" checked={design.stars} onChange={(v) => set("stars", v)} />
          <Toggle label="Imágenes flotantes" checked={design.float_images} onChange={(v) => set("float_images", v)} />
          <Toggle label="Tarjetas de vidrio" checked={design.glass_cards} onChange={(v) => set("glass_cards", v)} />
          <Toggle label="Aparición suave" checked={design.fade_in} onChange={(v) => set("fade_in", v)} />
          <Toggle label="Animar aunque el celular tenga “reducir movimiento”" checked={design.force_motion} onChange={(v) => set("force_motion", v)} />
        </>
      )}
    </div>
  );
}

function StatsTab({ landing }: { landing: Landing }) {
  const [days, setDays] = useState(15);
  const [stats, setStats] = useState<LandingStats | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    api.landingStats(landing.id, days).then(setStats).catch((e) => setError(errText(e)));
  }, [landing.id, days]);
  const pct = (v: number | null) => (v === null ? "—" : `${(v * 100).toFixed(1)}%`);
  return (
    <div className="lp-form">
      <Field label="Período">
        <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
          <option value={1}>Hoy</option><option value={7}>7 días</option><option value={15}>15 días</option><option value={30}>30 días</option><option value={90}>90 días</option>
        </select>
      </Field>
      {error && <p className="error">{error}</p>}
      {stats && (
        <div className="lp-stats">
          <div><b>{stats.views}</b><span>Visitas</span></div>
          <div><b>{stats.clicks}</b><span>Clics al botón</span><small>{pct(stats.click_rate)} de las visitas</small></div>
          <div><b>{stats.chats}</b><span>Chats que llegaron</span><small>{pct(stats.chat_rate)} de los clics</small></div>
          <div><b>{stats.sales}</b><span>Ventas</span></div>
        </div>
      )}
      <p className="muted small">Un chat cuenta cuando el cliente manda el primer mensaje con su código; así sabemos de qué landing vino.</p>
    </div>
  );
}

/** Números que reciben los clics: se agregan desde un selector agrupado por tipo (se pueden mezclar). */
function NumberPicker({ numbers, selected, onToggle }: { numbers: WaNumber[]; selected: number[]; onToggle: (id: number) => void }) {
  const name = (n: WaNumber) => `${n.label}${n.phone ? ` · ${n.phone}` : ""}`;
  return (
    <>
      <select value="" aria-label="Agregar número" onChange={(e) => e.target.value && onToggle(Number(e.target.value))}>
        <option value="">Agregar un número…</option>
        {NUMBER_KINDS.map(({ kind, title }) => {
          const group = numbers.filter((n) => n.kind === kind && !selected.includes(n.id));
          return group.length > 0 && (
            <optgroup key={kind} label={title}>
              {group.map((n) => <option key={n.id} value={n.id}>{name(n)}</option>)}
            </optgroup>
          );
        })}
      </select>
      {numbers.filter((n) => selected.includes(n.id)).map((n) => (
        <Toggle key={n.id} label={name(n)} checked onChange={() => onToggle(n.id)} />
      ))}
    </>
  );
}

function Editor({ initial, numbers, onClose, onChanged }: {
  initial: Landing; numbers: WaNumber[]; onClose: () => void; onChanged: (l: Landing) => void;
}) {
  const [landing, setLanding] = useState(initial);
  const [tab, setTab] = useState<EditorTab>("general");
  const [device, setDevice] = useState<"desktop" | "mobile">("mobile");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);

  const [name, setName] = useState(initial.name);
  const [slug, setSlug] = useState(initial.slug);
  const [domain, setDomain] = useState(initial.domain ?? "");
  const [active, setActive] = useState(initial.status === "active");
  const [message, setMessage] = useState(initial.wa_message);
  const [auto, setAuto] = useState(initial.auto_redirect);
  const [seconds, setSeconds] = useState(initial.redirect_seconds);
  const [allNumbers, setAllNumbers] = useState(initial.all_numbers);
  const [numberIds, setNumberIds] = useState<number[]>(initial.number_ids);
  const [design, setDesign] = useState<LandingDesign>(initial.design);
  const [pixel, setPixel] = useState(initial.meta_pixel_id ?? "");
  const [token, setToken] = useState("");
  const [testCode, setTestCode] = useState(initial.meta_test_event_code ?? "");

  const link = linkOf(landing);

  // Mientras el link automático no esté activo, se consulta su estado (aparece el botón para aprobarlo
  // y, cuando queda activo, el link pasa a ser el propio). Solo se actualizan esos campos.
  const pending = landing.link_state !== null && landing.link_state !== "online";
  const landingRef = useRef(landing);
  landingRef.current = landing;
  useEffect(() => {
    if (!pending) return;
    const timer = setInterval(() => {
      api.landing(landing.id).then((fresh) => {
        const prev = landingRef.current;
        if (prev.link_state === fresh.link_state && prev.link_auth_url === fresh.link_auth_url && prev.public_url === fresh.public_url) return;
        const merged = { ...prev, link_state: fresh.link_state, link_auth_url: fresh.link_auth_url, public_url: fresh.public_url };
        setLanding(merged);
        onChanged(merged);
      }).catch(() => undefined);
    }, 5000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, landing.id]);

  const fail = (e: unknown) => { setError(errText(e)); setNotice(""); };
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  const apply = (updated: Landing, text: string) => {
    setLanding(updated);
    onChanged(updated);
    setError("");
    setNotice(text);
  };

  const run = async (fn: () => Promise<void>) => {
    setSaving(true);
    setError("");
    setNotice("");
    try { await fn(); } catch (e) { fail(e); } finally { setSaving(false); }
  };

  const saveGeneral = () => run(async () => {
    const updated = await api.updateLanding(landing.id, {
      name, slug, domain: domain.trim(), status: active ? "active" : "paused", wa_message: message, auto_redirect: auto,
      redirect_seconds: seconds, all_numbers: allNumbers, number_ids: numberIds,
    });
    setDomain(updated.domain ?? "");
    apply(updated, "Guardado");
  });
  const saveDesign = () => run(async () => { apply(await api.saveLandingDesign(landing.id, design), "Diseño guardado"); });
  const saveMeta = () => run(async () => {
    const updated = await api.saveLandingMeta(landing.id, {
      meta_pixel_id: pixel.trim() || null, meta_test_event_code: testCode.trim() || null,
      ...(token.trim() ? { meta_access_token: token.trim() } : {}),
    });
    setToken("");
    apply(updated, "Meta guardado");
  });
  const clearToken = () => run(async () => { apply(await api.saveLandingMeta(landing.id, { clear_meta_token: true }), "Token quitado"); });

  const copy = async () => {
    try { await navigator.clipboard.writeText(link); setNotice("Link copiado"); } catch { setNotice(link); }
  };

  const previewLoader = useCallback(() => api.previewDraft(design, auto, seconds), [design, auto, seconds]);
  const toggleNumber = (id: number) => setNumberIds((ids) => (ids.includes(id) ? ids.filter((n) => n !== id) : [...ids, id]));

  const tabs: [EditorTab, string][] = [["general", "General"], ["meta", "Meta Pixel"], ["design", "Diseño"], ["stats", "Métricas"]];

  return (
    <div className="lp-editor">
      <div className="lp-editor-main">
        <div className="lp-editor-head">
          <button className="ghost" onClick={onClose}>← Volver</button>
          <strong>{landing.name}</strong>
          <span className="spacer" />
          <button onClick={copy}>Copiar link</button>
          <a className="btn-link" href={link} target="_blank" rel="noreferrer">Abrir</a>
        </div>
        <div className="lp-tabs" role="tablist">
          {tabs.map(([key, text]) => (
            <button key={key} role="tab" aria-selected={tab === key} className={tab === key ? "on" : ""} onClick={() => setTab(key)}>{text}</button>
          ))}
        </div>
        {error && <p className="error">{error}</p>}
        {notice && !error && <p className="lp-notice">{notice}</p>}

        {tab === "general" && (
          <div className="lp-form">
            <Field label="Nombre"><input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Ruta" hint="Identifica la landing dentro del sistema">
              <input value={slug} maxLength={60} onChange={(e) => setSlug(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ""))} />
            </Field>
            <AutoLink landing={landing} />
            <Field label="Dominio propio (opcional)" hint={`Link actual: ${link}.${landing.link_state ? " El link propio se crea solo con la ruta; completá esto solo si tenés un dominio comprado." : ""} Si lo completás, esa dirección muestra solo esta landing (ej: promo.tudominio.com).`}>
              <input value={domain} maxLength={200} placeholder="promo.tudominio.com" onChange={(e) => setDomain(e.target.value.toLowerCase().trim())} />
            </Field>
            <Toggle label="Landing activa" checked={active} onChange={setActive} />
            <Field label="Mensaje de WhatsApp" hint="{ref} se reemplaza por el código que identifica el clic. {nombre} es opcional.">
              <textarea rows={3} value={message} maxLength={500} onChange={(e) => setMessage(e.target.value)} />
            </Field>
            <Toggle label="Abrir WhatsApp automáticamente" checked={auto} onChange={setAuto} />
            {auto && (
              <Field label="Segundos de espera" hint="No funciona si pedís el nombre antes.">
                <input type="number" min={1} max={60} value={seconds} onChange={(e) => setSeconds(Math.min(60, Math.max(1, Number(e.target.value) || 1)))} />
              </Field>
            )}
            <h3>Números que reciben los clics</h3>
            <Toggle label="Todos los números conectados" checked={allNumbers} onChange={setAllNumbers} />
            {!allNumbers && (numbers.length === 0 ? <p className="muted small">Todavía no hay números cargados.</p> : (
              <NumberPicker numbers={numbers} selected={numberIds} onToggle={toggleNumber} />
            ))}
            <p className="muted small">Los clics se reparten entre los números conectados, empezando por el que menos recibió.</p>
            <div className="actions lp-save">
              <button className="primary" disabled={saving || !name.trim() || !slug} onClick={saveGeneral}>{saving ? "Guardando…" : "Guardar"}</button>
              <SaveStatus saving={saving} notice={notice} error={error} />
            </div>
          </div>
        )}

        {tab === "meta" && (
          <div className="lp-form">
            <p className="muted small">Si dejás esto vacío se usan el Pixel y el token generales del servidor (.env). Si cargás Pixel y token acá, las ventas que vengan de esta landing se envían a este Pixel.</p>
            <Field label="Pixel ID"><input inputMode="numeric" value={pixel} onChange={(e) => setPixel(e.target.value.replace(/\D/g, ""))} /></Field>
            <Field label="Token de acceso (Conversions API)" hint={landing.has_meta_token ? `Guardado, termina en ${landing.meta_token_hint}. Pegá uno nuevo para reemplazarlo.` : "Todavía no hay token guardado."}>
              <input type="password" autoComplete="off" placeholder={landing.has_meta_token ? "••••••••••••" : ""} value={token} onChange={(e) => setToken(e.target.value)} />
            </Field>
            <Field label="Código de prueba (opcional)" hint="Lo ves en Meta → Probar eventos. Sacalo cuando termines de probar.">
              <input value={testCode} maxLength={60} onChange={(e) => setTestCode(e.target.value)} />
            </Field>
            <div className="actions lp-save">
              <button className="primary" disabled={saving} onClick={saveMeta}>{saving ? "Guardando…" : "Guardar"}</button>
              {landing.has_meta_token && <button className="danger" disabled={saving} onClick={clearToken}>Quitar token</button>}
              <SaveStatus saving={saving} notice={notice} error={error} />
            </div>
          </div>
        )}

        {tab === "design" && (
          <>
            <DesignTab landing={landing} design={design} setDesign={setDesign} onError={fail} />
            <div className="lp-form">
              <div className="actions lp-save">
                <button className="primary" disabled={saving} onClick={saveDesign}>{saving ? "Guardando…" : "Guardar diseño"}</button>
                <SaveStatus saving={saving} notice={notice} error={error} />
              </div>
            </div>
          </>
        )}

        {tab === "stats" && <StatsTab landing={landing} />}
      </div>

      <aside className="lp-preview">
        <div className="lp-switch">
          <button className={device === "mobile" ? "on" : ""} onClick={() => setDevice("mobile")}>Celular</button>
          <button className={device === "desktop" ? "on" : ""} onClick={() => setDevice("desktop")}>Computadora</button>
        </div>
        <div className={`lp-device ${device}`}>
          <Preview load={previewLoader} mode={device} deps={[design, auto, seconds]} />
        </div>
        <p className="muted small">Así se ve ahora, aunque no hayas guardado. Acá no se registran visitas ni se carga el Pixel.</p>
      </aside>
    </div>
  );
}

function Thumb({ landing }: { landing: Landing }) {
  const load = useCallback(() => api.previewSaved(landing.id), [landing.id]);
  return (
    <div className="lp-thumb">
      <Preview load={load} deps={[landing.id, landing.updated_at]} />
    </div>
  );
}

export default function Landings() {
  const [items, setItems] = useState<Landing[] | null>(null);
  const [numbers, setNumbers] = useState<WaNumber[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [newName, setNewName] = useState("");

  const load = useCallback(() => api.landings().then(setItems).catch((e) => setError(errText(e))), []);
  useEffect(() => {
    load();
    api.numbers().then(setNumbers).catch(() => undefined);
  }, [load]);

  const current = useMemo(() => items?.find((l) => l.id === editing) ?? null, [items, editing]);

  const create = async () => {
    if (!newName.trim()) return;
    try {
      const created = await api.createLanding(newName.trim());
      setNewName("");
      await load();
      setEditing(created.id);
    } catch (e) { setError(errText(e)); }
  };
  const act = async (fn: () => Promise<unknown>, text?: string) => {
    try { await fn(); await load(); setError(""); if (text) setNotice(text); } catch (e) { setError(errText(e)); }
  };
  const copyLink = async (l: Landing) => {
    const url = linkOf(l);
    try { await navigator.clipboard.writeText(url); setNotice("Link copiado"); } catch { setNotice(url); }
  };

  if (current) {
    return (
      <Editor
        key={current.id}
        initial={current}
        numbers={numbers}
        onClose={() => { setEditing(null); load(); }}
        onChanged={(l) => setItems((list) => list?.map((x) => (x.id === l.id ? l : x)) ?? list)}
      />
    );
  }

  return (
    <div className="page wide">
      <h1 className="page-title">Landings</h1>
      <p className="muted">Páginas donde llega el anuncio: el cliente toca el botón y se abre WhatsApp con tu número, con el clic ya identificado para Meta.</p>
      <div className="inline lp-new">
        <input placeholder="Nombre de la nueva landing" value={newName} maxLength={120} onChange={(e) => setNewName(e.target.value)} onKeyDown={(e) => e.key === "Enter" && create()} />
        <span />
        <button className="primary" disabled={!newName.trim()} onClick={create}>Crear landing</button>
      </div>
      {error && <p className="error">{error}</p>}
      {notice && !error && <p className="lp-notice">{notice}</p>}
      {items === null && !error && <p className="muted">Cargando…</p>}
      {items?.length === 0 && <div className="empty"><strong>Todavía no hay landings</strong>Creá la primera con el nombre de la campaña.</div>}
      <div className="lp-grid">
        {items?.map((l) => (
          <article className="card lp-card" key={l.id}>
            <Thumb landing={l} />
            <div className="row">
              <strong>{l.name}</strong>
              <span className={l.status === "active" ? "status s-WORKING" : "status"}>{l.status === "active" ? "Activa" : "Pausada"}</span>
            </div>
            <code className="lp-url">{linkOf(l)}</code>
            <p className="muted small">
              {l.views} visitas · {l.clicks} clics · {l.meta_pixel_id && l.has_meta_token ? "Meta: Pixel y token propios" : "Meta: usa el Pixel general"}
            </p>
            <div className="actions">
              <button onClick={() => copyLink(l)}>Copiar link</button>
              <button className="primary" onClick={() => setEditing(l.id)}>Editar</button>
              <a className="btn-link" href={linkOf(l)} target="_blank" rel="noreferrer">Abrir</a>
              <button className="ghost" onClick={() => act(() => api.duplicateLanding(l.id), "Copia creada (pausada)")}>Duplicar</button>
              <button
                className="danger"
                onClick={() => { if (window.confirm(`¿Borrar la landing “${l.name}”? El link deja de funcionar.`)) act(() => api.deleteLanding(l.id)); }}
              >
                Borrar
              </button>
            </div>
          </article>
        ))}
      </div>
    </div>
  );
}
