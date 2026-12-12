"use client";
import React, { useState } from "react";
import { ChevronDownIcon, ChevronRightIcon } from "./Icons";

type ExpandableSectionProps = {
  title: string;
  subtitle?: string;
  badge?: React.ReactNode;
  defaultOpen?: boolean;
  children: React.ReactNode;
  className?: string;
};

export default function ExpandableSection({
  title,
  subtitle,
  badge,
  defaultOpen = false,
  children,
  className = "",
}: ExpandableSectionProps) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <div className={`rounded-lg border border-slate-200 bg-white ${className}`}>
      <div className="flex w-full items-center justify-between gap-3 px-4 py-3.5 transition-colors hover:bg-slate-50/70">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="flex min-w-0 flex-1 items-start gap-2.5 text-left"
        >
          <span className="mt-0.5 shrink-0 text-slate-400">
            {open ? <ChevronDownIcon className="h-4 w-4" /> : <ChevronRightIcon className="h-4 w-4" />}
          </span>
          <span className="min-w-0">
            <span className="block text-sm font-medium text-slate-900">{title}</span>
            {subtitle && <span className="mt-0.5 block text-xs leading-relaxed text-slate-500">{subtitle}</span>}
          </span>
        </button>
        {badge && <div className="shrink-0">{badge}</div>}
      </div>
      {open && <div className="border-t border-slate-100 px-4 py-4">{children}</div>}
    </div>
  );
}
