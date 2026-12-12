"use client";
import Link from "next/link";
import React, { useEffect, useState } from "react";
import {
  formatExactTimestamp,
  formatRelativeTime,
  humanizeAction,
  humanizeCategory,
  humanizeExecutionMode,
  humanizeIncidentStatus,
  humanizeRisk,
  humanizeSeverity,
} from "../lib/humanize";
import { buildActivityTimeline } from "../lib/investigationFormatter";
import { Health, IncidentRecord, PlanStep, SystemStatus } from "../services/api";
import {
  BookOpenIcon,
  CheckCircleIcon,
  ClockIcon,
  ShieldIcon,
} from "./Icons";
import InfoTooltip from "./InfoTooltip";
import InvestigationProgressPanel from "./InvestigationProgressPanel";
import StructuredInvestigationReport from "./StructuredInvestigationReport";

type DetailTab = "report" | "progress" | "remediation" | "alerts" | "history";

type IncidentDetailViewProps = {
  incident: IncidentRecord;
  sysStatus: SystemStatus | null;
  machines?: Health[];
  defaultTab?: DetailTab;
  busyResolve?: boolean;
  busyRun?: boolean;
  busyMode?: boolean;
  onApproveStep: (inc: IncidentRecord, step: PlanStep) => void;
  onResolveIncident: (inc: IncidentRecord) => void;
  onDiagnoseMachine?: (machineId: string) => void;
  onEnableSimMode?: () => void;
};

export default function IncidentDetailView({
  incident,
  sysStatus,
  machines = [],
  defaultTab = "report",
  busyResolve = false,
  busyRun = false,
  busyMode = false,
  onApproveStep,
  onResolveIncident,
  onDiagnoseMachine,
  onEnableSimMode,
}: IncidentDetailViewProps) {
  const [activeTab, setActiveTab] = useState<DetailTab>(defaultTab);
  const [checkedChecks, setCheckedChecks] = useState<Record<string, boolean>>({});

  // Reset checklist when switching incidents; sync defaultTab if explicitly changed
  useEffect(() => {
    setCheckedChecks({});
  }, [incident.incident_id]);

  useEffect(() => {
    setActiveTab(defaultTab);
  }, [defaultTab]);

  const sev = humanizeSeverity(incident.severity);
  const st = humanizeIncidentStatus(incident.status);
  const relatedAlerts = incident.related_alerts ?? [];
  const timeline = buildActivityTimeline(incident);
  const steps: PlanStep[] =
    incident.remediation_plan.steps && incident.remediation_plan.steps.length > 0
      ? incident.remediation_plan.steps
      : [
          {
            action_id: incident.remediation_plan.recommended_action,
            description: incident.remediation_plan.description,
            risk: incident.remediation_plan.risk,
            reversible: incident.remediation_plan.reversible,
            rollback: incident.remediation_plan.rollback,
            safety_decision: incident.remediation_plan.safety_decision,
          },
        ];

  const primaryStep =
    steps.find((s) => s.action_id === incident.remediation_plan.recommended_action) ?? steps[0];

  const upstreamTargetId = (() => {
    const candidates = incident.correlation_summary?.dependency_impact?.upstream_root_candidates;
    if (!candidates?.length) return null;
    const target = candidates[0];
    const m = machines.find((x) => x.machine_id === target || x.hostname === target);
    return m?.machine_id ?? null;
  })();

  const isObserveMode = sysStatus?.operating_mode === "observe";
  const hasNonBlockedStep = steps.some((s) => s.safety_decision.execution_mode !== "BLOCKED");
  const executedActions = incident.remediation_plan.executed_actions ?? [];

  const tabs: { id: DetailTab; label: string; count?: number }[] = [
    { id: "report", label: "AI Investigation" },
    { id: "progress", label: "Investigation Progress" },
    { id: "remediation", label: "Actions & Remediation", count: steps.length },
    { id: "alerts", label: "Related Alerts", count: relatedAlerts.length },
    { id: "history", label: "Activity History", count: timeline.length },
  ];

  return (
    <div className="min-w-0 space-y-5">
      {/* Overview Header Card */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${sev.pill}`}>
                <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${sev.dot}`} />
                {sev.label}
              </span>
              <span className={`rounded-full border px-2.5 py-0.5 font-medium ${st.pill}`}>
                {st.label}
              </span>
              <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-700">
                {incident.data_source === "REAL" ? "Real server" : "Simulated server"}
              </span>
              {incident.primary_category && (
                <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                  {humanizeCategory(incident.primary_category)}
                </span>
              )}
            </div>

            <h2 className="mt-3 text-lg font-semibold leading-snug text-slate-900 sm:text-xl">
              {incident.primary_cause}
            </h2>
          </div>

          {incident.status !== "RESOLVED" && incident.status !== "NO_INCIDENT" && (
            <button
              type="button"
              disabled={busyResolve}
              onClick={() => onResolveIncident(incident)}
              className="shrink-0 rounded-md border border-emerald-300 bg-white px-3.5 py-2 text-xs font-semibold text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
            >
              {busyResolve ? "Saving…" : "Mark Incident Resolved"}
            </button>
          )}
        </div>

        {/* Structured Overview Metadata Grid */}
        <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-slate-100 pt-4 text-xs sm:grid-cols-4">
          <div>
            <dt className="text-slate-500">Affected Server</dt>
            <dd className="mt-1 font-semibold text-slate-900">
              <Link
                href={`/machines/${incident.machine_id}`}
                className="text-blue-700 hover:underline"
              >
                {incident.hostname}
              </Link>
            </dd>
          </div>
          <div>
            <dt className="text-slate-500">Current Status</dt>
            <dd className="mt-1 font-semibold text-slate-900">{st.label}</dd>
          </div>
          <div>
            <dt className="text-slate-500">Time Detected</dt>
            <dd className="mt-1 font-medium text-slate-900" title={formatExactTimestamp(incident.created_at)}>
              {formatRelativeTime(incident.created_at)}
              <span className="block text-[11px] font-normal text-slate-500">
                {formatExactTimestamp(incident.created_at)}
              </span>
            </dd>
          </div>
          <div>
            <dt className="flex items-center gap-1 text-slate-500">
              <span>Assessment Confidence</span>
              <InfoTooltip
                label="Assessment Confidence"
                explanation="Indicates how strongly the collected telemetry, correlations, and past incident matches support the primary cause."
              />
            </dt>
            <dd className="mt-1 font-semibold text-slate-900">
              {incident.confidence > 0 && incident.primary_category !== "unknown"
                ? `${Math.round(incident.confidence * 100)}%`
                : "Insufficient evidence"}
            </dd>
          </div>
        </dl>
      </section>

      {/* Navigation Tabs */}
      <div className="overflow-x-auto border-b border-slate-200">
        <div role="tablist" aria-label="Incident details sections" className="flex min-w-max gap-1">
          {tabs.map((t) => {
            const active = activeTab === t.id;
            return (
              <button
                key={t.id}
                role="tab"
                type="button"
                aria-selected={active}
                onClick={() => setActiveTab(t.id)}
                className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors ${
                  active
                    ? "border-slate-900 text-slate-900"
                    : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
                }`}
              >
                <span>{t.label}</span>
                {typeof t.count === "number" && (
                  <span
                    className={`rounded-full px-2 py-0.5 text-[11px] font-semibold leading-none ${
                      active ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-600"
                    }`}
                  >
                    {t.count}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {/* Tab 1: Structured AI Investigation Report */}
      {activeTab === "report" && (
        <StructuredInvestigationReport
          incident={incident}
          sysStatus={sysStatus}
          upstreamTargetId={upstreamTargetId}
          busyRun={busyRun}
          busyMode={busyMode}
          onApproveStep={onApproveStep}
          onDiagnoseUpstream={onDiagnoseMachine}
          onEnableSimMode={onEnableSimMode}
          onJumpToRemediation={() => setActiveTab("remediation")}
        />
      )}

      {/* Tab 2: Interactive Investigation Progress */}
      {activeTab === "progress" && <InvestigationProgressPanel incident={incident} />}

      {/* Tab 3: Recommended Actions & Remediation */}
      {activeTab === "remediation" && (
        <div className="space-y-6">
          {/* Primary Remediation Approval Panel */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="text-base font-semibold text-slate-900">Primary Recommended Action</h3>
                  <span
                    className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${
                      humanizeRisk(incident.remediation_plan.risk).tone
                    }`}
                  >
                    {humanizeRisk(incident.remediation_plan.risk).label}
                  </span>
                </div>

                <p className="mt-2 text-base font-medium text-slate-900">
                  {humanizeAction(incident.remediation_plan.recommended_action).label}
                </p>
                <p className="prose-measure mt-1 text-sm leading-relaxed text-slate-600">
                  {incident.remediation_plan.description}
                </p>
                <p className="mt-2 text-xs text-slate-500">
                  <span className="font-medium text-slate-700">Rollback / Undo:</span>{" "}
                  {incident.remediation_plan.rollback}
                </p>
              </div>

              <div className="shrink-0">
                {incident.status === "MITIGATED" || incident.remediation_plan.executed ? (
                  <div className="inline-flex items-center gap-1.5 rounded-md border border-emerald-200 bg-emerald-50 px-3.5 py-2 text-xs font-semibold text-emerald-800">
                    <CheckCircleIcon className="h-4 w-4 text-emerald-600" />
                    <span>
                      Action completed
                      {incident.remediation_plan.approved_by
                        ? ` by ${incident.remediation_plan.approved_by}`
                        : ""}
                    </span>
                  </div>
                ) : primaryStep.safety_decision.execution_mode === "BLOCKED" ? (
                  <span
                    title={primaryStep.safety_decision.reason}
                    className="inline-flex items-center gap-1.5 rounded-md border border-red-200 bg-red-50 px-3.5 py-2 text-xs font-medium text-red-800"
                  >
                    <ShieldIcon className="h-4 w-4" />
                    <span>Blocked by safety policy</span>
                  </span>
                ) : isObserveMode ? (
                  <button
                    type="button"
                    disabled
                    title="Enable Simulation mode below to approve simulated actions."
                    className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-slate-100 px-3.5 py-2 text-xs font-medium text-slate-500"
                  >
                    <ShieldIcon className="h-4 w-4" />
                    <span>Disabled in View-only mode</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => onApproveStep(incident, primaryStep)}
                    className="rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
                  >
                    Approve Simulated Action
                  </button>
                )}
              </div>
            </div>

            {/* Safety Gate Banner */}
            <div className="mt-5 flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-700">
              <div className="flex items-start gap-2.5">
                <ShieldIcon className="mt-0.5 h-4 w-4 shrink-0 text-slate-500" />
                <div className="leading-relaxed">
                  <span className="font-semibold text-slate-900">
                    Safety Gate ({humanizeExecutionMode(primaryStep.safety_decision.execution_mode)}):
                  </span>{" "}
                  {primaryStep.safety_decision.reason}
                  <span className="ml-2 text-slate-500">
                    · Estimated fleet impact: {primaryStep.safety_decision.blast_radius_pct}%
                  </span>
                </div>
              </div>

              {isObserveMode && hasNonBlockedStep && onEnableSimMode && (
                <button
                  type="button"
                  disabled={busyMode}
                  onClick={onEnableSimMode}
                  className="shrink-0 rounded-md bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {busyMode ? "Enabling…" : "Enable Simulation Mode"}
                </button>
              )}
            </div>
          </section>

          {/* Individual Interactive Actions */}
          <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
            <h3 className="text-base font-semibold text-slate-900">Step-by-Step Remediation Plan</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Each step can be reviewed and approved individually.
            </p>

            <ol className="mt-4 space-y-3">
              {steps.map((stItem, idx) => {
                const riskMeta = humanizeRisk(stItem.risk);
                const stepDone = executedActions.includes(stItem.action_id);
                const isBlocked = stItem.safety_decision.execution_mode === "BLOCKED";
                const canRun = !stepDone && !isBlocked && !isObserveMode;

                return (
                  <li
                    key={stItem.action_id}
                    className="flex flex-col justify-between gap-4 rounded-lg border border-slate-200 bg-slate-50/70 p-4 sm:flex-row sm:items-center"
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-slate-900 text-xs font-semibold text-white">
                          {idx + 1}
                        </span>
                        <span className="text-sm font-semibold text-slate-900">
                          {humanizeAction(stItem.action_id).label}
                        </span>
                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${riskMeta.tone}`}>
                          {riskMeta.label}
                        </span>
                      </div>
                      <p className="mt-1.5 text-sm leading-relaxed text-slate-700">{stItem.description}</p>
                      <p className="mt-1 text-xs text-slate-500">
                        <span className="font-medium text-slate-600">Undo option:</span> {stItem.rollback}
                      </p>
                      {isBlocked && (
                        <p className="mt-1 text-xs text-red-700">
                          {stItem.safety_decision.reason}
                        </p>
                      )}
                    </div>

                    <div className="shrink-0">
                      {stepDone ? (
                        <span className="inline-flex items-center gap-1 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800">
                          <CheckCircleIcon className="h-3.5 w-3.5 text-emerald-600" />
                          <span>Executed</span>
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={!canRun}
                          title={
                            canRun
                              ? `Approve and run step ${idx + 1}`
                              : isBlocked
                                ? stItem.safety_decision.reason
                                : "Enable Simulation Mode first"
                          }
                          onClick={() => onApproveStep(incident, stItem)}
                          className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100 disabled:bg-slate-100 disabled:text-slate-400"
                        >
                          Approve Step {idx + 1}
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          </section>

          {/* Troubleshooting Guide / Runbook */}
          {incident.runbook && (
            <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <BookOpenIcon className="h-4 w-4 text-slate-500" />
                  <h3 className="text-base font-semibold text-slate-900">
                    Troubleshooting Checklist: {incident.runbook.title}
                  </h3>
                </div>
                <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                  Est. {incident.runbook.expected_resolution_minutes} min
                </span>
              </div>
              <p className="prose-measure mt-1.5 text-sm leading-relaxed text-slate-600">
                {incident.runbook.summary}
              </p>

              {incident.runbook.checks.length > 0 && (
                <ul className="mt-4 space-y-2">
                  {incident.runbook.checks.map((chk, idx) => {
                    const key = `chk-${idx}`;
                    const checked = Boolean(checkedChecks[key]);
                    return (
                      <li key={key}>
                        <label className="flex cursor-pointer items-start gap-2.5 rounded-md border border-slate-200 bg-slate-50/70 px-3.5 py-2.5 text-sm text-slate-800 hover:bg-slate-50">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() =>
                              setCheckedChecks((prev) => ({ ...prev, [key]: !prev[key] }))
                            }
                            className="mt-0.5 h-4 w-4 rounded border-slate-300 text-slate-900"
                            style={{ minHeight: "auto" }}
                          />
                          <span className={checked ? "text-slate-400 line-through" : ""}>{chk}</span>
                        </label>
                      </li>
                    );
                  })}
                </ul>
              )}

              <div className="mt-4 rounded-md border border-amber-200 bg-amber-50/70 p-3 text-xs text-amber-950">
                <span className="font-semibold">When to escalate:</span> {incident.runbook.escalation}
              </div>
            </section>
          )}
        </div>
      )}

      {/* Tab 4: Related Alerts & Infrastructure Context */}
      {activeTab === "alerts" && (
        <div className="space-y-6">
          <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
            <h3 className="text-base font-semibold text-slate-900">
              Related Alerts ({relatedAlerts.length})
            </h3>
            <p className="mt-0.5 text-xs text-slate-500">
              Individual active alerts linked to {incident.hostname} when this investigation ran.
            </p>

            {relatedAlerts.length === 0 ? (
              <div className="mt-4 rounded-md border border-dashed border-slate-300 bg-slate-50 p-6 text-center">
                <p className="text-sm font-medium text-slate-800">No active alerts were linked</p>
                <p className="mt-1 text-xs text-slate-500">
                  This investigation was triggered directly on server telemetry rather than an active alert.
                </p>
              </div>
            ) : (
              <div className="mt-4 space-y-3">
                {relatedAlerts.map((alert, idx) => {
                  const aSev = humanizeSeverity(alert.severity);
                  return (
                    <div
                      key={alert.alert_id ?? `alert-${idx}`}
                      className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${aSev.pill}`}>
                            <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${aSev.dot}`} />
                            {aSev.label}
                          </span>
                          {alert.status && (
                            <span className="rounded bg-white px-2 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                              {alert.status}
                            </span>
                          )}
                          {alert.created_at && (
                            <span className="text-slate-500">
                              {formatRelativeTime(alert.created_at)}
                            </span>
                          )}
                        </div>
                        <p className="mt-2 text-sm font-semibold text-slate-900">{alert.title}</p>
                        {alert.description && (
                          <p className="mt-1 text-xs leading-relaxed text-slate-600">
                            {alert.description}
                          </p>
                        )}
                      </div>
                      <Link
                        href="/alerts"
                        className="shrink-0 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        Manage in Alerts
                      </Link>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* Correlated Servers & Rack Context */}
          {(incident.correlation_summary.notes.length > 0 ||
            incident.correlation_summary.correlated_machines.length > 0) && (
            <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
              <h3 className="text-base font-semibold text-slate-900">
                Connected &amp; Nearby Server Context
              </h3>
              {incident.correlation_summary.notes.length > 0 && (
                <ul className="mt-3 list-disc space-y-1.5 pl-5 text-sm leading-relaxed text-slate-700">
                  {incident.correlation_summary.notes.map((n, i) => (
                    <li key={i}>{n}</li>
                  ))}
                </ul>
              )}
              {incident.correlation_summary.correlated_machines.length > 0 && (
                <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
                  {incident.correlation_summary.correlated_machines.map((cm, i) => (
                    <div
                      key={`${cm.hostname}-${i}`}
                      className="flex items-center justify-between rounded-md border border-slate-200 bg-slate-50 px-3.5 py-2.5 text-xs"
                    >
                      <div>
                        <p className="font-semibold text-slate-900">{cm.hostname}</p>
                        <p className="text-slate-500">
                          {cm.relationship === "shared_physical_host"
                            ? "Shares physical hardware"
                            : "Related peer server"}
                        </p>
                      </div>
                      {cm.cpu_correlation !== null && (
                        <span className="rounded bg-white px-2 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                          {Math.round(Math.abs(cm.cpu_correlation) * 100)}% load match
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </div>
      )}

      {/* Tab 5: Chronological Activity History */}
      {activeTab === "history" && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
          <div className="flex items-center gap-2">
            <ClockIcon className="h-4 w-4 text-slate-500" />
            <h3 className="text-base font-semibold text-slate-900">Activity History</h3>
          </div>
          <p className="mt-0.5 text-xs text-slate-500">
            Chronological log of detection, investigation, operator approvals, and resolution.
          </p>

          <ol className="mt-5 space-y-4 border-l-2 border-slate-200 pl-5">
            {timeline.map((ev) => {
              const dotColor =
                ev.tone === "success"
                  ? "bg-emerald-600"
                  : ev.tone === "warning"
                    ? "bg-amber-600"
                    : ev.tone === "info"
                      ? "bg-blue-600"
                      : "bg-slate-400";
              return (
                <li key={ev.id} className="relative">
                  <span
                    aria-hidden
                    className={`absolute -left-[1.6rem] top-1 h-2.5 w-2.5 rounded-full ring-4 ring-white ${dotColor}`}
                  />
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <p className="text-sm font-semibold text-slate-900">{ev.title}</p>
                    <span className="text-xs text-slate-500" title={formatExactTimestamp(ev.timestamp)}>
                      {formatRelativeTime(ev.timestamp)} · {formatExactTimestamp(ev.timestamp)}
                    </span>
                  </div>
                  <p className="prose-measure mt-1 text-sm leading-relaxed text-slate-600">
                    {ev.description}
                  </p>
                </li>
              );
            })}
          </ol>
        </section>
      )}
    </div>
  );
}
