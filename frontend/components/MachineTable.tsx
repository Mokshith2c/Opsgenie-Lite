"use client";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { formatRelativeTime } from "../lib/humanize";
import type { Health } from "../services/api";
import { ArrowRightIcon } from "./Icons";
import InfoTooltip from "./InfoTooltip";

const RANK: Record<Health["status"], number> = {
  CRITICAL: 0,
  WARNING: 1,
  OFFLINE: 2,
  NO_DATA: 3,
  HEALTHY: 4,
};

const STATUS_META: Record<
  Health["status"],
  { label: string; dot: string; pill: string }
> = {
  CRITICAL: { label: "Critical", dot: "bg-red-600", pill: "border-red-200 bg-red-50 text-red-800" },
  WARNING: { label: "Warning", dot: "bg-amber-500", pill: "border-amber-200 bg-amber-50 text-amber-800" },
  OFFLINE: { label: "Offline", dot: "bg-slate-400", pill: "border-slate-200 bg-slate-100 text-slate-700" },
  NO_DATA: { label: "Waiting for data", dot: "bg-slate-300", pill: "border-slate-200 bg-slate-50 text-slate-600" },
  HEALTHY: { label: "Healthy", dot: "bg-emerald-600", pill: "border-emerald-200 bg-emerald-50 text-emerald-800" },
};

type MachineTableProps = {
  machines: Health[];
  allMachines?: Health[];
  onDiagnose?: (machineId: string) => void;
  diagnosingId?: string | null;
};

export default function MachineTable({
  machines,
  allMachines,
  onDiagnose,
  diagnosingId,
}: MachineTableProps) {
  // Briefly mark servers whose status just changed so live updates are noticeable
  const prevStatus = useRef(new Map<string, Health["status"]>());
  const [changed, setChanged] = useState<Set<string>>(new Set());
  useEffect(() => {
    const now = new Set<string>();
    machines.forEach((m) => {
      const before = prevStatus.current.get(m.machine_id);
      if (before && before !== m.status) now.add(m.machine_id);
      prevStatus.current.set(m.machine_id, m.status);
    });
    if (now.size === 0) return;
    setChanged(now);
    const t = setTimeout(() => setChanged(new Set()), 2500);
    return () => clearTimeout(t);
  }, [machines]);

  const hostLookup = new Map((allMachines ?? machines).map((m) => [m.machine_id, m.hostname]));
  const rows = [...machines].sort(
    (a, b) => RANK[a.status] - RANK[b.status] || a.hostname.localeCompare(b.hostname)
  );

  return (
    <ul className="divide-y divide-slate-200 overflow-hidden rounded-lg border border-slate-200 bg-white">
      {rows.map((m) => {
        const l = m.latest;
        const meta = STATUS_META[m.status];
        const needsAttention = m.status === "CRITICAL" || m.status === "WARNING" || m.status === "OFFLINE";
        const hostName = m.shares_resources_with
          ? hostLookup.get(m.shares_resources_with) ?? m.shares_resources_with
          : null;

        return (
          <li
            key={m.machine_id}
            className={`flex flex-col gap-4 p-5 transition-colors duration-700 motion-reduce:transition-none hover:bg-slate-50/70 md:flex-row md:items-center md:justify-between md:px-6 ${
              changed.has(m.machine_id) ? "bg-amber-50" : ""
            }`}
          >
            {/* Left: Identity & Issue summary */}
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2.5">
                <Link
                  href={`/machines/${m.machine_id}`}
                  className="text-base font-semibold text-slate-900 hover:text-blue-700 hover:underline"
                >
                  {m.hostname}
                </Link>
                <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.pill}`}>
                  <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${meta.dot}`} />
                  {meta.label}
                </span>
                <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                  {m.data_source === "REAL" ? `Real (${m.platform})` : "Simulated"}
                </span>
              </div>

              {m.reasons.length > 0 && (
                <p className={`mt-2 text-sm leading-relaxed ${needsAttention ? "font-medium text-slate-800" : "text-slate-600"}`}>
                  {m.reasons.join(" · ")}
                </p>
              )}

              {hostName && (
                <p className="mt-1.5 text-xs text-amber-800">
                  Shares physical hardware with <span className="font-medium">{hostName}</span>
                </p>
              )}

              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
                {m.score !== null && (
                  <span className="inline-flex items-center gap-1">
                    <span>Health score: {m.score}/100</span>
                    <InfoTooltip
                      label="Health Score"
                      explanation="Calculated from CPU, memory, disk, temperature, and error thresholds. 100 means all monitored metrics are within normal limits."
                    />
                  </span>
                )}
                <span>Updated {formatRelativeTime(m.last_seen)}</span>
                {m.temperature !== "Sensor unavailable" && <span>Temp: {m.temperature}</span>}
                {l?.fan_rpm != null && <span>Fan: {Math.round(l.fan_rpm)} RPM</span>}
                {l?.disk_io_errors ? (
                  <span className="font-medium text-red-700">{l.disk_io_errors} disk errors</span>
                ) : null}
              </div>
            </div>

            {/* Middle: Resource Vitals */}
            <div className="w-full shrink-0 md:w-60">
              {l ? (
                <dl className="grid grid-cols-3 gap-2.5 rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5">
                  {(
                    [
                      ["CPU", l.cpu_percent, m.thresholds?.cpu_percent],
                      ["Memory", l.ram_percent, m.thresholds?.ram_percent],
                      ["Disk", l.disk_percent, m.thresholds?.disk_percent],
                    ] as const
                  ).map(([label, val, t]) => {
                    const warn = t?.warn ?? Infinity;
                    const crit = t?.crit ?? Infinity;
                    const color =
                      val >= crit
                        ? "text-red-700 font-semibold"
                        : val >= warn
                          ? "text-amber-700 font-semibold"
                          : "text-slate-900 font-medium";
                    return (
                      <div key={label}>
                        <dt className="text-[11px] text-slate-500">{label}</dt>
                        <dd className={`text-sm ${color}`}>{val.toFixed(0)}%</dd>
                      </div>
                    );
                  })}
                </dl>
              ) : (
                <p className="text-xs text-slate-500">No readings received yet</p>
              )}
            </div>

            {/* Right: Clear Next Actions */}
            <div className="flex shrink-0 items-center gap-2">
              {needsAttention && onDiagnose && (
                <button
                  type="button"
                  onClick={() => onDiagnose(m.machine_id)}
                  disabled={diagnosingId === m.machine_id}
                  className="inline-flex items-center justify-center rounded-md bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {diagnosingId === m.machine_id ? "Investigating…" : "Investigate"}
                </button>
              )}
              <Link
                href={`/machines/${m.machine_id}`}
                className="inline-flex items-center gap-1 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                <span>Details</span>
                <ArrowRightIcon className="h-3.5 w-3.5 text-slate-400" />
              </Link>
            </div>
          </li>
        );
      })}
    </ul>
  );
}
