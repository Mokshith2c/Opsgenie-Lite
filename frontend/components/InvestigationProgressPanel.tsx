"use client";
import React, { useEffect, useState } from "react";
import { useLiveEvent } from "./LiveProvider";
import { buildInvestigationStages, InvestigationStageStatus } from "../lib/investigationFormatter";
import { IncidentRecord } from "../services/api";
import { CheckCircleIcon, ChevronDownIcon, ChevronRightIcon, InfoIcon } from "./Icons";

type InvestigationProgressPanelProps = {
  incident?: IncidentRecord | null;
  isRunning?: boolean;
  runningHostname?: string;
  /** Server being investigated; progress events for it are streamed from the backend. */
  runningMachineId?: string;
};

type ProgressEvent = { stage: string; status: "running" | "done" | "failed"; detail?: string };

// Order of the real backend steps (see backend/workflows/incident_graph.py)
const LIVE_STAGES: { id: string; title: string; waiting: string }[] = [
  { id: "snapshot", title: "Read the server's current state", waiting: "Metrics, open alerts and recent history." },
  { id: "evidence", title: "Run diagnostic checks", waiting: "Rack peers, dependencies, similar past incidents." },
  { id: "root_cause", title: "Rank the likely cause", waiting: "Weighs the evidence gathered above." },
  { id: "remediation", title: "Check safe next steps", waiting: "Proposes a reversible action and runs safety checks." },
  { id: "saved", title: "Save the incident report", waiting: "Stores the result so you can review it." },
];

const STATUS_BADGE: Record<InvestigationStageStatus, { label: string; style: string }> = {
  completed: { label: "Completed", style: "border-emerald-200 bg-emerald-50 text-emerald-800" },
  skipped: { label: "Not needed", style: "border-slate-200 bg-slate-100 text-slate-600" },
  limited: { label: "Limited data", style: "border-amber-200 bg-amber-50 text-amber-800" },
  unavailable: { label: "Unavailable", style: "border-red-200 bg-red-50 text-red-800" },
  in_progress: { label: "In progress", style: "border-blue-200 bg-blue-50 text-blue-800" },
  pending: { label: "Pending", style: "border-slate-200 bg-slate-50 text-slate-500" },
};

const TOOL_LABELS: Record<string, string> = {
  get_machine_snapshot: "Server snapshot",
  get_rack_status: "Rack cooling peers",
  get_dependency_impact: "Connected services",
  get_cross_machine_correlations: "Other servers behaving the same way",
  find_similar_incidents: "Similar past incidents",
  lookup_runbook: "Runbook lookup",
};

function useInvestigationEvents(machineId: string | undefined, active: boolean) {
  const [events, setEvents] = useState<ProgressEvent[]>([]);
  useEffect(() => {
    if (active) setEvents([]);
  }, [active, machineId]);
  useLiveEvent((ev) => {
    if (!active || ev.type !== "investigation_progress") return;
    const p = ev.payload as ProgressEvent & { machine_id?: string };
    if (machineId && p.machine_id !== machineId) return;
    setEvents((prev) => [...prev, { stage: p.stage, status: p.status, detail: p.detail }]);
  });
  return events;
}

function RunningView({ hostname, events }: { hostname?: string; events: ProgressEvent[] }) {
  const latest = new Map<string, ProgressEvent>();
  events.forEach((e) => {
    if (e.stage !== "tool") latest.set(e.stage, e);
  });
  const tools = events.filter((e) => e.stage === "tool");
  const firstOpen = LIVE_STAGES.findIndex((st) => latest.get(st.id)?.status !== "done");

  return (
    <section aria-live="polite" className="rounded-lg border border-blue-200 bg-white p-5 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Investigating {hostname ?? "server"}…</h3>
          <p className="mt-0.5 text-xs text-slate-600">Each step appears here as the backend finishes it.</p>
        </div>
        <span className="inline-flex items-center gap-2 rounded-full border border-blue-200 bg-blue-50 px-3 py-1 text-xs font-medium text-blue-800">
          <span className="h-2 w-2 animate-pulse rounded-full bg-blue-600 motion-reduce:animate-none" />
          <span>In progress</span>
        </span>
      </div>

      <ol className="mt-5 space-y-2.5">
        {LIVE_STAGES.map((st, idx) => {
          const ev = latest.get(st.id);
          const done = ev?.status === "done";
          const failed = ev?.status === "failed";
          const current = !done && !failed && idx === firstOpen;
          return (
            <li
              key={st.id}
              className={`flex items-start gap-3 rounded-md border px-3.5 py-2.5 text-sm transition-colors ${
                failed
                  ? "border-red-200 bg-red-50/60"
                  : current
                    ? "border-blue-200 bg-blue-50/60"
                    : done
                      ? "border-emerald-200/70 bg-emerald-50/40"
                      : "border-slate-200 bg-slate-50/50 opacity-70"
              }`}
            >
              <span className="mt-0.5 shrink-0">
                {done ? (
                  <CheckCircleIcon className="h-4 w-4 text-emerald-600" />
                ) : current ? (
                  <span className="block h-4 w-4 animate-spin rounded-full border-2 border-blue-600 border-t-transparent motion-reduce:animate-none" />
                ) : (
                  <span className={`block h-4 w-4 rounded-full border-2 ${failed ? "border-red-500" : "border-slate-300"}`} />
                )}
              </span>
              <div className="min-w-0">
                <p className="font-medium text-slate-900">{st.title}</p>
                <p className="text-xs text-slate-600">{ev?.detail || st.waiting}</p>
                {st.id === "evidence" && tools.length > 0 && (
                  <ul className="mt-1.5 flex flex-wrap gap-1.5">
                    {tools.map((t, i) => (
                      <li
                        key={i}
                        className={`rounded border px-2 py-0.5 text-[11px] ${
                          t.status === "done"
                            ? "border-emerald-200 bg-white text-emerald-800"
                            : "border-red-200 bg-white text-red-700"
                        }`}
                      >
                        {TOOL_LABELS[t.detail ?? ""] ?? (t.detail ?? "").replace(/_/g, " ")}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

export default function InvestigationProgressPanel({
  incident,
  isRunning = false,
  runningHostname,
  runningMachineId,
}: InvestigationProgressPanelProps) {
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const events = useInvestigationEvents(runningMachineId, isRunning);

  if (isRunning) return <RunningView hostname={runningHostname} events={events} />;

  if (!incident) return null;

  const stages = buildInvestigationStages(incident);
  const anyExpanded = stages.some((s) => expandedIds[s.id]);

  const toggleAll = () => {
    const nextState = !anyExpanded;
    const map: Record<string, boolean> = {};
    stages.forEach((s) => {
      map[s.id] = nextState;
    });
    setExpandedIds(map);
  };

  const toggleOne = (id: string) => {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  return (
    <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="text-base font-semibold text-slate-900">Investigation Progress</h3>
          <p className="mt-0.5 text-xs text-slate-500">
            Click any stage below to inspect what was checked and what the system found.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium text-slate-700">
            {incident.analysis_method === "llm_tool_calling"
              ? "AI tool-calling"
              : "Rules-based triage"}
          </span>
          <button
            type="button"
            onClick={toggleAll}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-50"
            style={{ minHeight: "auto" }}
          >
            {anyExpanded ? "Collapse all" : "Expand all"}
          </button>
        </div>
      </div>

      {incident.analysis_method !== "llm_tool_calling" && (
        <div className="mt-4 flex items-start gap-2.5 rounded-md border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-950">
          <InfoIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
          <p className="leading-relaxed">
            This investigation used the deterministic rules-based triage engine rather than live AI model tool-calling. All checks shown below reflect actual telemetry and historical comparisons.
          </p>
        </div>
      )}

      <ol className="mt-5 space-y-2.5">
        {stages.map((stage, idx) => {
          const expanded = Boolean(expandedIds[stage.id]);
          const badge = STATUS_BADGE[stage.status];
          return (
            <li key={stage.id} className="overflow-hidden rounded-lg border border-slate-200 bg-white">
              <button
                type="button"
                aria-expanded={expanded}
                onClick={() => toggleOne(stage.id)}
                className="flex w-full items-start justify-between gap-3 px-4 py-3.5 text-left transition-colors hover:bg-slate-50"
              >
                <div className="flex min-w-0 items-start gap-3">
                  <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-100 text-xs font-semibold text-slate-700">
                    {idx + 1}
                  </span>
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-slate-900">{stage.title}</span>
                      <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${badge.style}`}>
                        {stage.statusLabel || badge.label}
                      </span>
                    </div>
                    <p className="mt-1 text-xs leading-relaxed text-slate-600">{stage.summary}</p>
                  </div>
                </div>
                <span className="mt-1 shrink-0 text-slate-400">
                  {expanded ? (
                    <ChevronDownIcon className="h-4 w-4" />
                  ) : (
                    <ChevronRightIcon className="h-4 w-4" />
                  )}
                </span>
              </button>

              {expanded && (
                <div className="border-t border-slate-100 bg-slate-50/70 px-4 py-3.5 text-xs">
                  {stage.details.length > 0 && (
                    <ul className="list-disc space-y-1.5 pl-5 leading-relaxed text-slate-700">
                      {stage.details.map((d, i) => (
                        <li key={i}>{d}</li>
                      ))}
                    </ul>
                  )}

                  {stage.toolActivities.length > 0 && (
                    <div className="mt-3 space-y-2 border-t border-slate-200/80 pt-3">
                      <p className="font-semibold text-slate-700">Diagnostic checks performed</p>
                      {stage.toolActivities.map((act) => (
                        <div
                          key={act.id}
                          className="rounded-md border border-slate-200 bg-white p-3"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-medium text-slate-900">{act.title}</span>
                            <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-600">
                              {act.statusLabel}
                            </span>
                          </div>
                          <p className="mt-1 text-slate-600">{act.summary}</p>
                          {act.findings.length > 0 && (
                            <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-slate-700">
                              {act.findings.map((f, fIdx) => (
                                <li key={fIdx}>{f}</li>
                              ))}
                            </ul>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
