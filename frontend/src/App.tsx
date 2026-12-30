import { useEffect, useState } from "react";
import { api, getToken, setToken } from "./api";
import Bot from "./pages/Bot";
import Chat from "./pages/Chat";
import Login from "./pages/Login";
import Numbers from "./pages/Numbers";
import Pipeline from "./pages/Pipeline";
import Landings from "./pages/Landings";
import Waha from "./pages/Waha";
import { Icon, OrbitMark } from "./components";
import { useMessageNotifications } from "./hooks/useMessageNotifications";
import type { PermissionState } from "./notifications";
import type { User } from "./types";

type Tab = "chat" | "pipeline" | "numbers" | "bot" | "landings" | "waha";

const ADMIN_TABS: Tab[] = ["bot", "landings", "waha"];
const PENDING_REFRESH_MS = 60_000;

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [checking, setChecking] = useState(Boolean(getToken()));

  useEffect(() => {
    if (!getToken()) return;
    api.me().then(setUser).catch(() => setToken(null)).finally(() => setChecking(false));
  }, []);

  useEffect(() => {
    const onLogout = () => setUser(null);
    window.addEventListener("rcm-logout", onLogout);
    return () => window.removeEventListener("rcm-logout", onLogout);
  }, []);

  if (checking) return <div className="center muted">Cargando…</div>;
  if (!user) return <Login onLogin={setUser} />;
  return (
    <Panel
      user={user}
      onLogout={() => {
        setToken(null);
        setUser(null);
      }}
    />
  );
}

function NotifyBanner({ permission, onAsk, onClose }: { permission: PermissionState; onAsk: () => void; onClose: () => void }) {
  if (permission === "unsupported" || permission === "granted") return null;
  return (
    <div className="notify-banner" role="region" aria-label="Notificaciones">
      {permission === "default" ? (
        <>
          <span>
            <strong>Activar notificaciones de mensajes nuevos</strong>
            <span className="muted"> · Solo avisan con el panel abierto en una pestaña del navegador.</span>
          </span>
          <button className="primary" onClick={onAsk}>Activar</button>
        </>
      ) : (
        <span>
          <strong>Notificaciones bloqueadas.</strong>
          <span className="muted"> Para habilitarlas tocá el candado de la barra de direcciones → Notificaciones → Permitir, y recargá. Solo avisan con el panel abierto en una pestaña.</span>
        </span>
      )}
      <button className="ghost notify-close" onClick={onClose} aria-label="Cerrar aviso">×</button>
    </div>
  );
}

function Panel({ user, onLogout }: { user: User; onLogout: () => void }) {
  const [tab, setTab] = useState<Tab>("chat");
  const [openConversation, setOpenConversation] = useState<number | null>(null);
  const [openNonce, setOpenNonce] = useState(0);

  const goToChat = (conversationId: number) => {
    setOpenConversation(conversationId);
    setOpenNonce((n) => n + 1);
    setTab("chat");
  };

  const notify = useMessageNotifications(goToChat);

  // Sugerencias del bot sin decidir: se muestran como contador en la pestaña
  const [pending, setPending] = useState(0);
  const [aiError, setAiError] = useState<string | null>(null); // la IA del bot está en pausa por un error
  const isAdmin = user.role === "admin";
  useEffect(() => {
    if (!isAdmin) return;
    const load = () => { api.learningPending().then((r) => { setPending(r.count); setAiError(r.ai_error ?? null); }).catch(() => undefined); };
    load();
    const timer = window.setInterval(load, PENDING_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [isAdmin]);

  const labels: Record<Tab, string> = { chat: "Chat", pipeline: "Pipeline", numbers: "Números", bot: "Bot", landings: "Landings", waha: "WAHA" };

  return (
    <div className="app">
      <nav className="rail" aria-label="Secciones">
        <span className="brand" title="Universia Control">
          <OrbitMark size={30} />
        </span>
        {(["chat", "pipeline", "numbers", "bot", "landings", "waha"] as Tab[]).filter((t) => !ADMIN_TABS.includes(t) || user.role === "admin").map((t) => (
          <button key={t} className={tab === t ? "rail-tab active" : "rail-tab"} onClick={() => setTab(t)} aria-current={tab === t ? "page" : undefined}>
            <Icon name={t} />
            <span>{labels[t]}</span>
            {t === "bot" && aiError && <span className="badge rail-badge rail-alert" role="alert" aria-label={`IA del bot desactivada: ${aiError}`} title={`IA del bot desactivada: ${aiError}`}>!</span>}
            {t === "bot" && !aiError && pending > 0 && <span className="badge rail-badge" aria-label={`${pending} sugerencias pendientes`}>{pending}</span>}
          </button>
        ))}
        <span className="spacer" />
        <button
          className={notify.muted ? "rail-tab bell muted-bell" : "rail-tab bell"}
          onClick={notify.toggleMuted}
          aria-pressed={notify.muted}
          aria-label={notify.muted ? "Activar sonido y notificaciones" : "Silenciar sonido y notificaciones"}
          title={notify.muted ? "Silenciado: tocá para activar" : "Sonido y notificaciones activados"}
        >
          <Icon name={notify.muted ? "bell-off" : "bell"} />
          <span>{notify.muted ? "Silencio" : "Avisos"}</span>
        </button>
        <span className="who" title={user.email}>{user.name}</span>
        <button className="rail-tab" onClick={onLogout}>
          <Icon name="logout" />
          <span>Salir</span>
        </button>
      </nav>
      <main>
        {!notify.bannerClosed && !notify.muted && (
          <NotifyBanner permission={notify.permission} onAsk={notify.askPermission} onClose={notify.closeBanner} />
        )}
        <div className="main-body">
          {tab === "chat" && <Chat user={user} initialConversationId={openConversation} openNonce={openNonce} />}
          {tab === "pipeline" && <Pipeline onOpenChat={goToChat} />}
          {tab === "numbers" && <Numbers user={user} />}
          {tab === "bot" && user.role === "admin" && <Bot onOpenChat={goToChat} onPending={setPending} onAiError={setAiError} />}
          {tab === "landings" && user.role === "admin" && <Landings />}
          {tab === "waha" && user.role === "admin" && <Waha />}
        </div>
      </main>
    </div>
  );
}
