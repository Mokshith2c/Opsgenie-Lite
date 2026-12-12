"use client";
import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { connectLiveStream } from "../services/api";

export type LiveEvent = { type: string; payload: unknown };
export type LiveState = "connecting" | "connected" | "reconnecting";

type LiveContextValue = {
  state: LiveState;
  subscribe: (handler: (ev: LiveEvent) => void) => () => void;
};

const LiveContext = createContext<LiveContextValue | null>(null);

/** One WebSocket for the whole app; pages subscribe to the events they care about. */
export function LiveProvider({ children }: { children: React.ReactNode }) {
  const [state, setState] = useState<LiveState>("connecting");
  const handlers = useRef(new Set<(ev: LiveEvent) => void>());

  useEffect(() => {
    let hasConnected = false;
    return connectLiveStream(
      (ev) => handlers.current.forEach((h) => h(ev)),
      (connected) => {
        if (connected) hasConnected = true;
        setState(connected ? "connected" : hasConnected ? "reconnecting" : "connecting");
      }
    );
  }, []);

  const subscribe = useCallback((handler: (ev: LiveEvent) => void) => {
    handlers.current.add(handler);
    return () => {
      handlers.current.delete(handler);
    };
  }, []);

  return <LiveContext.Provider value={{ state, subscribe }}>{children}</LiveContext.Provider>;
}

export function useLiveState(): LiveState {
  return useContext(LiveContext)?.state ?? "connecting";
}

/** Run `handler` for every live event (latest handler is always used). */
export function useLiveEvent(handler: (ev: LiveEvent) => void) {
  const ctx = useContext(LiveContext);
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => ctx?.subscribe((ev) => ref.current(ev)), [ctx]);
}

/**
 * Reload data when a relevant live event arrives. Polling is only a fallback:
 * every `fallbackMs` while the socket is down, plus a slow safety refresh while it is up.
 */
export function useLiveRefresh(
  load: () => unknown,
  types: string[],
  { fallbackMs = 15000, reconcileMs = 60000 }: { fallbackMs?: number; reconcileMs?: number } = {}
) {
  const state = useLiveState();
  const loadRef = useRef(load);
  loadRef.current = load;
  const typesKey = types.join(",");
  const debounce = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    loadRef.current();
  }, [load]);

  useLiveEvent((ev) => {
    if (!typesKey.split(",").includes(ev.type)) return;
    // Coalesce bursts (a simulator tick emits many events) into one reload
    if (debounce.current) clearTimeout(debounce.current);
    debounce.current = setTimeout(() => loadRef.current(), 300);
  });

  useEffect(() => {
    const t = setInterval(() => loadRef.current(), state === "connected" ? reconcileMs : fallbackMs);
    return () => clearInterval(t);
  }, [state, fallbackMs, reconcileMs]);

  useEffect(() => () => {
    if (debounce.current) clearTimeout(debounce.current);
  }, []);
}
