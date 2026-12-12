"use client";
import React from "react";

type FeedbackBannerProps = {
  tone: "success" | "error" | "info" | "warning";
  message: string;
  action?: React.ReactNode;
  onDismiss?: () => void;
};

const STYLES = {
  success: "border-emerald-200 bg-emerald-50 text-emerald-900",
  error: "border-red-200 bg-red-50 text-red-900",
  info: "border-blue-200 bg-blue-50 text-blue-900",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
};

export default function FeedbackBanner({ tone, message, action, onDismiss }: FeedbackBannerProps) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={`flex flex-wrap items-center justify-between gap-3 rounded-md border px-3.5 py-2.5 text-sm ${STYLES[tone]}`}
    >
      <div className="flex-1">{message}</div>
      <div className="flex items-center gap-2">
        {action}
        {onDismiss && (
          <button
            type="button"
            onClick={onDismiss}
            aria-label="Dismiss message"
            className="rounded px-2 py-1 text-xs font-medium opacity-75 hover:bg-black/5 hover:opacity-100"
          >
            Dismiss
          </button>
        )}
      </div>
    </div>
  );
}
