import { useEffect, useRef } from "react";

declare global { interface Window { __WS_URL__?: string; } }

export type RealtimeEvent = { type: string; [key: string]: unknown };

// One live connection for the whole CRM page, shared by every part listening to it.
const listeners = new Set<(event: RealtimeEvent) => void>();
let shared: { token: string; stop: () => void } | null = null;
const emit = (event: RealtimeEvent) => listeners.forEach((listener) => listener(event));

function connectShared(token: string) {
  let socket: WebSocket | null = null;
  let stopped = false;
  let retry = 1000;
  let timer = 0;
  const connect = () => {
    socket = new WebSocket(`${window.__WS_URL__}?token=${encodeURIComponent(token)}`);
    socket.onopen = () => { retry = 1000; emit({ type: "realtime_connected" }); };
    socket.onmessage = ({ data }) => {
      try {
        const event = JSON.parse(data) as RealtimeEvent;
        if (event.type) emit(event);
      } catch { /* ignore malformed events */ }
    };
    socket.onclose = () => {
      if (stopped) return;
      timer = window.setTimeout(connect, retry);
      retry = Math.min(retry * 2, 30000);
    };
  };
  connect();
  return () => { stopped = true; window.clearTimeout(timer); socket?.close(); };
}

export function useRealtimeUpdates(token: string | null, onEvent: (event: RealtimeEvent) => void) {
  const callbackRef = useRef(onEvent);
  callbackRef.current = onEvent;
  useEffect(() => {
    if (!token || !window.__WS_URL__) return;
    const listener = (event: RealtimeEvent) => callbackRef.current(event);
    listeners.add(listener);
    if (shared?.token !== token) {
      shared?.stop();
      shared = { token, stop: connectShared(token) };
    }
    return () => {
      listeners.delete(listener);
      if (!listeners.size) {
        shared?.stop();
        shared = null;
      }
    };
  }, [token]);
}

// The leads whose chat box is open: their new messages show there, not as a notice.
export const openLeadChats = new Set<string>();
