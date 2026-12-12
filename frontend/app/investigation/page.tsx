"use client";
import { useLiveRefresh } from "../../components/LiveProvider";
import Link from "next/link";
import { useCallback, useState } from "react";
import ConfirmDialog from "../../components/ConfirmDialog";
import FeedbackBanner from "../../components/FeedbackBanner";
import { ArrowRightIcon, FlaskIcon, StethoscopeIcon } from "../../components/Icons";
import IncidentDetailView from "../../components/IncidentDetailView";
import InvestigationProgressPanel from "../../components/InvestigationProgressPanel";
import { useToast } from "../../components/ToastProvider";
import {
  formatRelativeTime,
  humanizeAction,
  humanizeExecutionMode,
  humanizeRisk,
  humanizeSeverity,
} from "../../lib/humanize";
import {
  analyzeIncident,
  approveRemediation,
  getIncidents,
  getMachines,
  getStatus,
  Health,
  IncidentRecord,
  PlanStep,
  resolveIncident,
  setSimulatorMode,
  SystemStatus,
} from "../../services/api";

export default function InvestigationPage() {
  const { pushToast } = useToast();
  const [machines, setMachines] = useState<Health[] | null>(null);
  const [incidents, setIncidents] = useState<IncidentRecord[]>([]);
  const [sysStatus, setSysStatus] = useState<SystemStatus | null>(null);
  const [selectedMachineId, setSelectedMachineId] = useState<string>("");
  const [activeIncident, setActiveIncident] = useState<IncidentRecord | null>(null);
  const [busyRun, setBusyRun] = useState(false);
  const [runningMachineId, setRunningMachineId] = useState("");
  const [busyApprove, setBusyApprove] = useState(false);
  const [busyResolve, setBusyResolve] = useState(false);
  const [busyMode, setBusyMode] = useState(false);
  const [confirmStep, setConfirmStep] = useState<{ inc: IncidentRecord; step: PlanStep } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [ms, incs, st] = await Promise.all([
        getMachines(),
        getIncidents(),
        getStatus().catch(() => null),
      ]);
      setMachines(ms);
      setIncidents(incs.incidents);
      if (st) setSysStatus(st);
      setSelectedMachineId((prev) => {
        if (prev && ms.some((m) => m.machine_id === prev)) return prev;
        const needy = ms.find((m) => m.status !== "HEALTHY");
        return needy?.machine_id ?? ms[0]?.machine_id ?? "";
      });
      setActiveIncident((prev) => {
        if (prev) {
          const updated = incs.incidents.find((i) => i.incident_id === prev.incident_id);
          return updated ?? prev;
        }
        return incs.incidents[0] ?? null;
      });
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useLiveRefresh(load, ["incident", "simulator", "metric"]);


  const handleInvestigate = async (machineId = selectedMachineId) => {
    if (!machineId) return;
    setRunningMachineId(machineId);
    setBusyRun(true);
    setError(null);
    try {
      const inc = await analyzeIncident(machineId);
      await load();
      setActiveIncident(inc);
      pushToast({
        tone: "success",
        title: "Investigation complete",
        message: `Structured report ready for ${inc.hostname}.`,
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Investigation failed", message: msg });
    } finally {
      setBusyRun(false);
    }
  };

  const handleConfirmApprove = async () => {
    if (!confirmStep) return;
    setBusyApprove(true);
    try {
      const res = await approveRemediation(confirmStep.inc.incident_id, confirmStep.step.action_id);
      const sd = res.execution.safety_decision as { execution_mode: string; reason: string };
      const msg = (res.execution.message as string) || sd.reason;
      pushToast({
        tone: res.execution.executed ? "success" : "info",
        title: humanizeExecutionMode(sd.execution_mode),
        message: msg,
      });
      setConfirmStep(null);
      await load();
    } catch (e) {
      pushToast({
        tone: "error",
        title: "Action failed",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setBusyApprove(false);
    }
  };

  const handleResolveIncident = async (inc: IncidentRecord) => {
    setBusyResolve(true);
    try {
      await resolveIncident(inc.incident_id);
      pushToast({
        tone: "success",
        title: "Incident resolved",
        message: `Marked incident for ${inc.hostname} as resolved.`,
      });
      await load();
    } catch (e) {
      pushToast({
        tone: "error",
        title: "Resolve failed",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setBusyResolve(false);
    }
  };

  const handleEnableSimMode = async () => {
    setBusyMode(true);
    try {
      await setSimulatorMode("simulate");
      if (activeIncident) {
        const fresh = await analyzeIncident(activeIncident.machine_id);
        await load();
        setActiveIncident(fresh);
      } else {
        await load();
      }
      pushToast({
        tone: "success",
        title: "Simulation mode enabled",
        message: "You can now approve simulated actions safely.",
      });
    } catch (e) {
      pushToast({
        tone: "error",
        title: "Mode switch failed",
        message: e instanceof Error ? e.message : String(e),
      });
    } finally {
      setBusyMode(false);
    }
  };

  const selectedMachine = machines?.find((m) => m.machine_id === selectedMachineId) ?? null;

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">AI Investigation</h1>
          <p className="prose-measure mt-1 text-sm text-slate-600">
            Run an interactive, step-by-step AI investigation on any server. Inspect diagnostic progress, verified evidence, and recommended actions in a structured report.
          </p>
        </div>
        {activeIncident && (
          <Link
            href={`/incidents?highlight=${encodeURIComponent(activeIncident.incident_id)}`}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <span>Open in Incidents</span>
            <ArrowRightIcon className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>

      {error && <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />}

      {/* Server Selection & Start Investigation Bar */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
          <div className="min-w-0 flex-1 space-y-1.5">
            <label htmlFor="investigation-server-select" className="block text-xs font-semibold uppercase tracking-wide text-slate-500">
              Target Server
            </label>
            <select
              id="investigation-server-select"
              value={selectedMachineId}
              onChange={(e) => setSelectedMachineId(e.target.value)}
              disabled={!machines || machines.length === 0 || busyRun}
              className="w-full max-w-md rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
            >
              {!machines && <option value="">Loading servers…</option>}
              {machines?.length === 0 && <option value="">No servers registered</option>}
              {machines?.map((m) => (
                <option key={m.machine_id} value={m.machine_id}>
                  {m.hostname} — {m.status === "HEALTHY" ? "Healthy" : m.status} ({m.data_source === "REAL" ? "Real" : "Simulated"})
                </option>
              ))}
            </select>
            {selectedMachine && (
              <p className="text-xs text-slate-500">
                {selectedMachine.reasons.length > 0
                  ? selectedMachine.reasons.join(" · ")
                  : "Operating normally"}
                {selectedMachine.latest
                  ? ` · CPU ${selectedMachine.latest.cpu_percent.toFixed(0)}%, Memory ${selectedMachine.latest.ram_percent.toFixed(0)}%`
                  : ""}
              </p>
            )}
          </div>

          <button
            type="button"
            onClick={() => handleInvestigate()}
            disabled={busyRun || !selectedMachineId}
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-md bg-slate-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <StethoscopeIcon className="h-4 w-4" />
            <span>{busyRun ? "Investigating…" : "Start Investigation"}</span>
          </button>
        </div>

        {/* Recent Investigation Quick Switcher */}
        {incidents.length > 0 && (
          <div className="mt-5 border-t border-slate-100 pt-4">
            <p className="mb-2 text-xs font-medium text-slate-500">Recent investigations</p>
            <div className="flex flex-wrap gap-2">
              {incidents.slice(0, 5).map((inc) => {
                const selected = activeIncident?.incident_id === inc.incident_id;
                const sev = humanizeSeverity(inc.severity);
                return (
                  <button
                    key={inc.incident_id}
                    type="button"
                    onClick={() => setActiveIncident(inc)}
                    className={`inline-flex items-center gap-2 rounded-md border px-3 py-1.5 text-xs transition-colors ${
                      selected
                        ? "border-slate-900 bg-slate-900 font-medium text-white"
                        : "border-slate-200 bg-slate-50 text-slate-700 hover:border-slate-300 hover:bg-white"
                    }`}
                  >
                    <span
                      aria-hidden
                      className={`h-1.5 w-1.5 rounded-full ${selected ? "bg-white" : sev.dot}`}
                    />
                    <span>{inc.hostname}</span>
                    <span className={selected ? "text-slate-300" : "text-slate-400"}>
                      {formatRelativeTime(inc.created_at)}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* Live Progress when running */}
      {busyRun && (
        <InvestigationProgressPanel
          isRunning
          runningHostname={selectedMachine?.hostname ?? selectedMachineId}
          runningMachineId={runningMachineId}
        />
      )}

      {/* Loading skeleton */}
      {!machines && !error && (
        <div className="h-72 animate-pulse rounded-lg border border-slate-200 bg-white" />
      )}

      {/* Empty state if no servers or no investigations yet */}
      {machines && machines.length === 0 && !busyRun && (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center">
          <h2 className="text-base font-semibold text-slate-900">No servers available to investigate</h2>
          <p className="mx-auto mt-1.5 max-w-md text-sm text-slate-600">
            Start virtual servers in Monitoring &amp; Lab or connect a real monitoring agent from the Dashboard first.
          </p>
          <Link
            href="/simulator"
            className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800"
          >
            <FlaskIcon className="h-3.5 w-3.5" />
            <span>Open Monitoring &amp; Lab</span>
          </Link>
        </div>
      )}

      {machines && machines.length > 0 && !activeIncident && !busyRun && (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center">
          <h2 className="text-base font-semibold text-slate-900">Ready to investigate</h2>
          <p className="mx-auto mt-1.5 max-w-md text-sm text-slate-600">
            Click <strong>Start Investigation</strong> above to inspect {selectedMachine?.hostname ?? "the selected server"} and generate a structured report.
          </p>
        </div>
      )}

      {/* Active Investigation Detail */}
      {activeIncident && !busyRun && (
        <IncidentDetailView
          incident={activeIncident}
          sysStatus={sysStatus}
          machines={machines ?? []}
          defaultTab="progress"
          busyResolve={busyResolve}
          busyRun={busyRun}
          busyMode={busyMode}
          onApproveStep={(inc, step) => setConfirmStep({ inc, step })}
          onResolveIncident={handleResolveIncident}
          onDiagnoseMachine={handleInvestigate}
          onEnableSimMode={handleEnableSimMode}
        />
      )}

      <ConfirmDialog
        open={Boolean(confirmStep)}
        title={confirmStep ? `Approve "${humanizeAction(confirmStep.step.action_id).label}"?` : ""}
        description={
          confirmStep
            ? `This will only change simulator state for ${confirmStep.inc.hostname}. ${confirmStep.step.description} No real machine command or external notification will be sent.`
            : ""
        }
        details={
          confirmStep
            ? [
                { label: "Target server", value: `${confirmStep.inc.hostname} (simulated only)` },
                { label: "Risk level", value: humanizeRisk(confirmStep.step.risk).label },
                { label: "Servers affected", value: `${confirmStep.step.safety_decision.blast_radius_pct}% of fleet` },
                { label: "How to undo", value: confirmStep.step.rollback },
              ]
            : undefined
        }
        confirmLabel="Confirm & Run"
        tone={confirmStep?.step.risk === "HIGH" ? "danger" : "primary"}
        busy={busyApprove}
        onConfirm={handleConfirmApprove}
        onCancel={() => setConfirmStep(null)}
      />
    </main>
  );
}
