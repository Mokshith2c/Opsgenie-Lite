"use client";
import { useId, useState } from "react";
import { HelpCircleIcon } from "./Icons";

type InfoTooltipProps = {
  label: string;
  explanation: string;
};

export default function InfoTooltip({ label, explanation }: InfoTooltipProps) {
  const [open, setOpen] = useState(false);
  const tipId = useId();

  return (
    <span
      className="relative inline-flex items-center align-middle"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        type="button"
        aria-label={`What does "${label}" mean?`}
        aria-expanded={open}
        aria-describedby={open ? tipId : undefined}
        onClick={() => setOpen((prev) => !prev)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
        className="inline-flex h-5 w-5 items-center justify-center rounded-full text-slate-400 transition-colors hover:bg-slate-100 hover:text-slate-700"
        style={{ minHeight: "auto" }}
      >
        <HelpCircleIcon className="h-3.5 w-3.5" />
      </button>
      {open && (
        <span
          id={tipId}
          role="tooltip"
          className="absolute bottom-full left-1/2 z-40 mb-2 w-64 -translate-x-1/2 rounded-lg border border-slate-200 bg-slate-900 px-3 py-2 text-left text-xs font-normal leading-relaxed text-slate-100 shadow-lg"
        >
          <span className="block font-semibold text-white">{label}</span>
          <span className="mt-0.5 block text-slate-300">{explanation}</span>
        </span>
      )}
    </span>
  );
}
