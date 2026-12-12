"use client";
import React, { createContext, useCallback, useContext, useState } from "react";
import { AlertTriangleIcon, CheckCircleIcon, InfoIcon, XIcon } from "./Icons";

export type ToastTone = "success" | "error" | "info" | "warning";

type ToastItem = {
  id: string;
  tone: ToastTone;
  title?: string;
  message: string;
  action?: ToastAction;
};

export type ToastAction = { label: string; onClick: () => void };

type ToastContextValue = {
  pushToast: (toast: { tone: ToastTone; title?: string; message: string; durationMs?: number; action?: ToastAction }) => void;
};

const ToastContext = createContext<ToastContextValue | null>(null);

const TONE_STYLES: Record<ToastTone, string> = {
  success: "border-emerald-200 bg-white text-slate-900",
  error: "border-red-200 bg-white text-slate-900",
  warning: "border-amber-200 bg-white text-slate-900",
  info: "border-slate-200 bg-white text-slate-900",
};

const ICON_TONE: Record<ToastTone, string> = {
  success: "text-emerald-600",
  error: "text-red-600",
  warning: "text-amber-600",
  info: "text-blue-600",
};

export function ToastProvider({ children }: { children: React.ReactNode }) {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback(
    ({
      tone,
      title,
      message,
      durationMs = 5000,
      action,
    }: {
      tone: ToastTone;
      title?: string;
      message: string;
      durationMs?: number;
      action?: ToastAction;
    }) => {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((prev) => [...prev.slice(-3), { id, tone, title, message, action }]);
      if (durationMs > 0) {
        setTimeout(() => dismiss(id), durationMs);
      }
    },
    [dismiss]
  );

  return (
    <ToastContext.Provider value={{ pushToast }}>
      {children}
      <div
        aria-live="polite"
        aria-label="Notifications"
        className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-full max-w-sm flex-col gap-2.5 px-4 sm:px-0"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            role={t.tone === "error" ? "alert" : "status"}
            className={`pointer-events-auto flex items-start gap-3 rounded-lg border p-3.5 shadow-lg ${TONE_STYLES[t.tone]}`}
          >
            <div className={`mt-0.5 shrink-0 ${ICON_TONE[t.tone]}`}>
              {t.tone === "success" && <CheckCircleIcon className="h-4 w-4" />}
              {t.tone === "error" || t.tone === "warning" ? <AlertTriangleIcon className="h-4 w-4" /> : null}
              {t.tone === "info" && <InfoIcon className="h-4 w-4" />}
            </div>
            <div className="min-w-0 flex-1">
              {t.title && <p className="text-xs font-semibold text-slate-900">{t.title}</p>}
              <p className="text-xs leading-relaxed text-slate-700">{t.message}</p>
            </div>
            {t.action && (
              <button
                type="button"
                onClick={() => {
                  t.action?.onClick();
                  dismiss(t.id);
                }}
                className="shrink-0 rounded-md border border-slate-300 px-2.5 py-1 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                {t.action.label}
              </button>
            )}
            <button
              type="button"
              onClick={() => dismiss(t.id)}
              aria-label="Dismiss notification"
              className="shrink-0 rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              style={{ minHeight: "auto" }}
            >
              <XIcon className="h-3.5 w-3.5" />
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastContextValue {
  const ctx = useContext(ToastContext);
  if (!ctx) {
    return { pushToast: () => {} };
  }
  return ctx;
}
