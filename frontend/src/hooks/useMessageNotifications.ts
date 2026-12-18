import { useCallback, useEffect, useRef, useState } from "react";
import {
  MessageNotifier,
  getActiveConversation,
  loadBannerClosed,
  loadMuted,
  notificationPermission,
  playPop,
  requestNotificationPermission,
  saveBannerClosed,
  saveMuted,
  showBrowserNotification,
  unlockAudio,
  type PermissionState,
} from "../notifications";
import { useRealtime } from "./useRealtime";

/**
 * Se monta una vez en App: avisa de los mensajes entrantes en cualquier pestaña del panel,
 * usando el mismo WebSocket que el chat.
 */
export function useMessageNotifications(openConversation: (id: number) => void) {
  const [muted, setMuted] = useState(loadMuted);
  const [permission, setPermission] = useState<PermissionState>(notificationPermission);
  const [bannerClosed, setBannerClosed] = useState(loadBannerClosed);

  const mutedRef = useRef(muted);
  mutedRef.current = muted;
  const openRef = useRef(openConversation);
  openRef.current = openConversation;

  const notifier = useRef<MessageNotifier | null>(null);
  if (!notifier.current) {
    const baseTitle = document.title.replace(/^\(\d+\)\s*/, "") || "Universia Control";
    notifier.current = new MessageNotifier({
      now: () => Date.now(),
      isVisible: () => document.visibilityState !== "hidden",
      hasFocus: () => document.hasFocus(),
      activeConversation: getActiveConversation,
      isMuted: () => mutedRef.current,
      playSound: playPop,
      notify: (req) => {
        showBrowserNotification(req);
        setPermission(notificationPermission()); // si el constructor falló, se esconde el aviso
      },
      setTitle: (title) => {
        document.title = title;
      },
      baseTitle,
      openConversation: (id) => openRef.current(id),
    });
    notifier.current.quiet(); // nada de lo que llegue al abrir el panel suena
  }

  useRealtime(
    (event) => notifier.current?.handle(event),
    () => notifier.current?.quiet(),
  );

  // El AudioContext se desbloquea con el primer gesto del usuario (política de autoplay).
  useEffect(() => {
    const unlock = () => unlockAudio();
    window.addEventListener("pointerdown", unlock, true);
    window.addEventListener("keydown", unlock, true);
    return () => {
      window.removeEventListener("pointerdown", unlock, true);
      window.removeEventListener("keydown", unlock, true);
    };
  }, []);

  // Al volver a la pestaña se limpia el contador del título.
  useEffect(() => {
    const back = () => notifier.current?.backInFront();
    document.addEventListener("visibilitychange", back);
    window.addEventListener("focus", back);
    return () => {
      document.removeEventListener("visibilitychange", back);
      window.removeEventListener("focus", back);
      notifier.current?.reset(); // al salir del panel el título vuelve a la normalidad
    };
  }, []);

  const toggleMuted = useCallback(() => {
    setMuted((m) => {
      saveMuted(!m);
      return !m;
    });
    unlockAudio();
  }, []);

  const askPermission = useCallback(async () => {
    unlockAudio();
    setPermission(await requestNotificationPermission());
  }, []);

  const closeBanner = useCallback(() => {
    saveBannerClosed(true);
    setBannerClosed(true);
  }, []);

  return { muted, toggleMuted, permission, askPermission, bannerClosed, closeBanner, notifier: notifier.current };
}
