import { useEffect, useRef } from "react";
import { getToken } from "../api";
import type { RealtimeEvent } from "../types";

type Listener = { onEvent: (event: RealtimeEvent) => void; onOpen?: () => void };

/**
 * Una sola conexión WebSocket para todo el panel, compartida por el chat y las notificaciones.
 * Se abre con el primer suscriptor y se cierra cuando se va el último. Reconecta sola.
 */
const listeners = new Set<Listener>();
let socket: WebSocket | null = null;
let retry = 0;
let timer: number | undefined;

function connect() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${proto}://${location.host}/ws?token=${getToken() ?? ""}`);
  socket = ws;
  ws.onopen = () => {
    retry = 0;
    listeners.forEach((l) => l.onOpen?.());
  };
  ws.onmessage = (e) => {
    let event: RealtimeEvent;
    try {
      event = JSON.parse(e.data) as RealtimeEvent;
    } catch {
      return; // mensaje inválido: se ignora
    }
    listeners.forEach((l) => {
      try {
        l.onEvent(event);
      } catch {
        /* un suscriptor con error no corta a los demás */
      }
    });
  };
  ws.onclose = () => {
    if (socket !== ws || listeners.size === 0) return;
    retry += 1;
    timer = window.setTimeout(connect, Math.min(1000 * 2 ** retry, 15000));
  };
}

export function subscribeRealtime(listener: Listener): () => void {
  listeners.add(listener);
  if (!socket) connect();
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      window.clearTimeout(timer);
      const ws = socket;
      socket = null;
      retry = 0;
      ws?.close();
    }
  };
}

/** Suscribe al canal en tiempo real. Los callbacks siempre ven el estado más reciente. */
export function useRealtime(onEvent: (event: RealtimeEvent) => void, onOpen?: () => void) {
  const handler = useRef(onEvent);
  handler.current = onEvent;
  const openHandler = useRef(onOpen);
  openHandler.current = onOpen;

  useEffect(
    () => subscribeRealtime({ onEvent: (e) => handler.current(e), onOpen: () => openHandler.current?.() }),
    [],
  );
}
