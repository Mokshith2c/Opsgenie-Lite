"use client";
import React from "react";
import { humanizeAction, humanizeCategory, humanizeRisk } from "../lib/humanize";
import { formatIncidentReport } from "../lib/investigationFormatter";
import { IncidentRecord, PlanStep, SystemStatus } from "../services/api";
import ExpandableSection from "./ExpandableSection";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  InfoIcon,
  ShieldIcon,
} from "./Icons";
import InfoTooltip from "./InfoTooltip";

type StructuredInvestigationReportProps = {
  incident: IncidentRecord;
  sysStatus: SystemStatus | null;
  upstreamTargetId?: string | null;
  busyRun?: boolean;
  busyMode?: boolean;
  onApproveStep?: (inc: IncidentRecord, step: PlanStep) => void;
  onDiagnoseUpstream?: (machineId: string) => void;
  onEnableSimMode?: () => void;
  onJumpToRemediation?: () => void;
};

export default function StructuredInvestigationReport({
  incident,
  sysStatus,
  upstreamTargetId,
  busyRun = false,
  busyMode = false,
  onApproveStep,
  onDiagnoseUpstream,
  onEnableSimMode,
  onJumpToRemediation,
}: StructuredInvestigationReportProps) {
  const report = formatIncidentReport(incident);
  const executedActions = incident.remediation_plan.executed_actions ?? [];
  const isObserveMode = sysStatus?.operating_mode === "observe";
  const hasNonBlockedAction = report.recommendedActions.some(
    (a) => a.step.safety_decision.execution_mode !== "BLOCKED"
  );

  return (
    <div className="space-y-6">
      {/* 1. Incident Summary */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Incident Summary
        </h3>
        <p className="mt-2 text-base font-medium text-slate-900">
          {report.incidentSummary.headline}
        </p>
        <div className="prose-measure mt-3 space-y-2.5 text-sm leading-relaxed text-slate-700">
          {report.incidentSummary.paragraphs.map((p, idx) => (
            <p key={idx}>{p}</p>
          ))}
        </div>

        {report.incidentSummary.observedMetrics.length > 0 && (
          <div className="mt-4 border-t border-slate-100 pt-4">
            <p className="mb-2 text-xs font-medium text-slate-500">Observed server readings</p>
            <dl className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
              {report.incidentSummary.observedMetrics.map((m) => (
                <div
                  key={m.label}
                  className="rounded-md border border-slate-200 bg-slate-50 px-3 py-2"
                >
                  <dt className="text-[11px] text-slate-500">{m.label}</dt>
                  <dd className="mt-0.5 text-sm font-semibold text-slate-900">{m.value}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </section>

      {/* 2. Possible Cause */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Possible Cause
          </h3>
          <span className="rounded-full border border-slate-200 bg-slate-50 px-2.5 py-0.5 text-xs font-medium text-slate-700">
            {report.possibleCause.categoryLabel}
          </span>
        </div>

        <p className="mt-2.5 text-base font-semibold text-slate-900">
          {report.possibleCause.title}
        </p>

        {report.possibleCause.explanationParagraphs.length > 0 && (
          <div className="prose-measure mt-2.5 space-y-2.5 text-sm leading-relaxed text-slate-700">
            {report.possibleCause.explanationParagraphs.map((p, idx) => (
              <p key={idx}>{p}</p>
            ))}
          </div>
        )}

        {incident.remediation_plan.target_note && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-amber-200 bg-amber-50 p-3.5 text-xs text-amber-950">
            <div className="flex items-start gap-2.5">
              <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-700" />
              <span className="leading-relaxed">{incident.remediation_plan.target_note}</span>
            </div>
            {upstreamTargetId && onDiagnoseUpstream && (
              <button
                type="button"
                onClick={() => onDiagnoseUpstream(upstreamTargetId)}
                disabled={busyRun}
                className="inline-flex items-center gap-1.5 rounded-md bg-amber-800 px-3 py-1.5 font-medium text-white hover:bg-amber-900 disabled:opacity-50"
              >
                <span>{busyRun ? "Investigating…" : "Investigate upstream server"}</span>
                <ArrowRightIcon className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        )}

        {report.possibleCause.alternativeCauses.length > 0 && (
          <div className="mt-4">
            <ExpandableSection
              title={`Other possibilities considered (${report.possibleCause.alternativeCauses.length})`}
              subtitle="Secondary hypotheses ranked lower during investigation"
              className="border-slate-200 bg-slate-50/50"
            >
              <ul className="space-y-2.5">
                {report.possibleCause.alternativeCauses.map((alt, idx) => (
                  <li
                    key={idx}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-slate-200 bg-white px-3.5 py-2.5 text-sm"
                  >
                    <div>
                      <p className="font-medium text-slate-800">{alt.cause}</p>
                      <p className="text-xs text-slate-500">{alt.categoryLabel}</p>
                    </div>
                    <span className="rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-700">
                      {alt.confidencePct}% match
                    </span>
                  </li>
                ))}
              </ul>
            </ExpandableSection>
          </div>
        )}
      </section>

      {/* 3. Supporting Evidence */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
          Supporting Evidence
        </h3>
        {report.supportingEvidence.length > 0 ? (
          <ul className="prose-measure mt-3 list-disc space-y-2 pl-5 text-sm leading-relaxed text-slate-700">
            {report.supportingEvidence.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        ) : (
          <p className="mt-3 text-sm text-slate-500">
            No supporting evidence items were recorded for this investigation.
          </p>
        )}
      </section>

      {/* 4. Recommended Actions */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
              Recommended Actions
            </h3>
            <p className="mt-1 text-xs text-slate-500">
              Step-by-step actions ordered by safety and effectiveness. Every change requires your approval.
            </p>
          </div>
          {onJumpToRemediation && (
            <button
              type="button"
              onClick={onJumpToRemediation}
              className="text-xs font-medium text-blue-700 hover:underline"
              style={{ minHeight: "auto" }}
            >
              Open full remediation view &rarr;
            </button>
          )}
        </div>

        <ol className="mt-4 space-y-3">
          {report.recommendedActions.map((act) => {
            const riskMeta = humanizeRisk(act.risk);
            const isDone =
              executedActions.includes(act.actionId) ||
              (incident.remediation_plan.executed &&
                incident.remediation_plan.recommended_action === act.actionId);
            const isBlocked = act.step.safety_decision.execution_mode === "BLOCKED";
            const canApprove =
              !isDone && !isBlocked && !isObserveMode && Boolean(onApproveStep);

            return (
              <li
                key={act.actionId}
                className="flex flex-col justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4 sm:flex-row sm:items-center"
              >
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-slate-900 text-xs font-semibold text-white">
                      {act.stepNumber}
                    </span>
                    <span className="text-sm font-semibold text-slate-900">{act.title}</span>
                    <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${riskMeta.tone}`}>
                      {riskMeta.label}
                    </span>
                    {act.reversible && (
                      <span className="rounded bg-slate-200/70 px-2 py-0.5 text-[11px] text-slate-700">
                        Reversible
                      </span>
                    )}
                  </div>
                  <p className="mt-1.5 text-sm leading-relaxed text-slate-700">{act.description}</p>
                  <p className="mt-1 text-xs text-slate-500">
                    <span className="font-medium text-slate-600">How to undo:</span> {act.rollback}
                  </p>
                </div>

                <div className="shrink-0">
                  {isDone ? (
                    <span className="inline-flex items-center gap-1.5 rounded-md border border-emerald-200 bg-emerald-50 px-3 py-1.5 text-xs font-medium text-emerald-800">
                      <CheckCircleIcon className="h-4 w-4 text-emerald-600" />
                      <span>Completed</span>
                    </span>
                  ) : canApprove ? (
                    <button
                      type="button"
                      onClick={() => onApproveStep?.(incident, act.step)}
                      className="rounded-md bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800"
                    >
                      Approve &amp; Run
                    </button>
                  ) : (
                    <span
                      title={
                        isBlocked
                          ? act.step.safety_decision.reason
                          : "Switch to Test lab mode to run simulated actions"
                      }
                      className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-600"
                    >
                      <ShieldIcon className="h-3.5 w-3.5 text-slate-400" />
                      <span>{isBlocked ? "Blocked by safety" : "View-only mode"}</span>
                    </span>
                  )}
                </div>
              </li>
            );
          })}
        </ol>

        {isObserveMode && hasNonBlockedAction && onEnableSimMode && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 bg-slate-50 px-4 py-3 text-xs text-slate-700">
            <div className="flex items-center gap-2">
              <InfoIcon className="h-4 w-4 shrink-0 text-slate-500" />
              <span>
                Currently in <strong>View-only mode</strong>. Enable Simulation mode to test approved fixes safely on virtual servers.
              </span>
            </div>
            <button
              type="button"
              disabled={busyMode}
              onClick={onEnableSimMode}
              className="rounded-md bg-slate-900 px-3 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
            >
              {busyMode ? "Enabling…" : "Enable Simulation Mode"}
            </button>
          </div>
        )}
      </section>

      {/* 5. Confidence and Limitations */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
              Confidence and Limitations
            </h3>
            <InfoTooltip
              label="Confidence Score"
              explanation="Reflects how strongly the server metrics, correlations, and past incident matches support the proposed cause. It is not a guarantee."
            />
          </div>

          <span
            className={`rounded-full border px-3 py-0.5 text-xs font-semibold ${
              report.confidenceAndLimitations.confidencePct === null
                ? "border-slate-200 bg-slate-100 text-slate-700"
                : report.confidenceAndLimitations.confidencePct >= 80
                  ? "border-emerald-200 bg-emerald-50 text-emerald-800"
                  : report.confidenceAndLimitations.confidencePct >= 60
                    ? "border-amber-200 bg-amber-50 text-amber-800"
                    : "border-red-200 bg-red-50 text-red-800"
            }`}
          >
            {report.confidenceAndLimitations.confidencePct !== null
              ? `${report.confidenceAndLimitations.confidencePct}% · ${report.confidenceAndLimitations.confidenceLabel}`
              : report.confidenceAndLimitations.confidenceLabel}
          </span>
        </div>

        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <div className="rounded-md border border-slate-200 bg-slate-50/60 p-4">
            <p className="text-xs font-semibold text-slate-900">What is confirmed</p>
            <ul className="mt-2 list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-slate-700">
              {report.confidenceAndLimitations.confirmedItems.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>

          <div className="rounded-md border border-slate-200 bg-slate-50/60 p-4">
            <p className="text-xs font-semibold text-slate-900">What remains uncertain</p>
            <ul className="mt-2 list-disc space-y-1.5 pl-4 text-xs leading-relaxed text-slate-700">
              {report.confidenceAndLimitations.uncertainItems.map((item, idx) => (
                <li key={idx}>{item}</li>
              ))}
            </ul>
          </div>
        </div>

        <p className="mt-3 text-xs text-slate-500">
          <span className="font-medium text-slate-700">
            {report.confidenceAndLimitations.methodLabel}:
          </span>{" "}
          {report.confidenceAndLimitations.methodDetail}
        </p>
      </section>

      {/* Historical Comparisons (when present) */}
      {incident.similar_incidents && incident.similar_incidents.length > 0 && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
          <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-500">
            Similar Past Incidents
          </h3>
          <p className="mt-1 text-xs text-slate-500">
            Previous incidents with matching telemetry symptoms and how they were resolved.
          </p>
          <div className="mt-4 grid gap-3 md:grid-cols-3">
            {incident.similar_incidents.map((sim) => (
              <div
                key={sim.incident_id}
                className="rounded-md border border-slate-200 bg-slate-50/70 p-3.5 text-xs"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-slate-900">
                    {humanizeCategory(sim.category)}
                  </span>
                  <span className="rounded bg-white px-2 py-0.5 font-medium text-slate-700 ring-1 ring-slate-200">
                    {Math.round(sim.similarity * 100)}% match
                  </span>
                </div>
                <p className="mt-2 leading-relaxed text-slate-700">{sim.root_cause}</p>
                {sim.actions_taken.length > 0 && (
                  <p className="mt-2 text-slate-600">
                    <span className="font-medium text-slate-800">Actions taken:</span>{" "}
                    {sim.actions_taken.map((a) => humanizeAction(a).label).join(", ")}
                  </p>
                )}
                {(sim.outcome || sim.resolution_minutes) && (
                  <p className="mt-1 text-slate-500">
                    {sim.outcome ? `Outcome: ${sim.outcome}` : ""}
                    {sim.resolution_minutes ? ` · Resolved in ${sim.resolution_minutes} min` : ""}
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
