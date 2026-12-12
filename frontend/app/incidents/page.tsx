"use client";
import { useLiveRefresh } from "../../components/LiveProvider";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useKeyboardShortcut } from "../../lib/useKeyboardShortcut";
import ConfirmDialog from "../../components/ConfirmDialog";
import FeedbackBanner from "../../components/FeedbackBanner";
import { ArrowRightIcon, SearchIcon } from "../../components/Icons";
import IncidentDetailView from "../../components/IncidentDetailView";
import InvestigationProgressPanel from "../../components/InvestigationProgressPanel";
import { useToast } from "../../components/ToastProvider";
import {
  formatRelativeTime,
  humanizeAction,
  humanizeExecutionMode,
  humanizeIncidentStatus,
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

function IncidentsContent() {
  const searchRef = useRef<HTMLInputElement>(null);
  useKeyboardShortcut("/", (e) => {
    e.preventDefault();
    searchRef.current?.focus();
  });
  const searchParams = useSearchParams();
  const highlightParam = searchParams.get("highlight");
  const isInvestigationView = searchParams.get("view") === "investigation";
  const { pushToast } = useToast();

  const [incidents, setIncidents] = useState<IncidentRecord[] | null>(null);
  const [machines, setMachines] = useState<Health[]>([]);
  const [sysStatus, setSysStatus] = useState<SystemStatus | null>(null);
  const [selectedMachine, setSelectedMachine] = useState<string>("");
  const [selectedIncidentId, setSelectedIncidentId] = useState<string | null>(null);
  const [filterTab, setFilterTab] = useState<"ALL" | "OPEN" | "DONE">("ALL");
  const [severityFilter, setSeverityFilter] = useState<string>("");
  const [query, setQuery] = useState("");
  const [busyRun, setBusyRun] = useState(false);
  const [runningMachineId, setRunningMachineId] = useState("");
  const [busyApprove, setBusyApprove] = useState(false);
  const [busyResolve, setBusyResolve] = useState(false);
  const [busyMode, setBusyMode] = useState(false);
  const [confirmStep, setConfirmStep] = useState<{ inc: IncidentRecord; step: PlanStep } | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [incs, ms, st] = await Promise.all([
        getIncidents(),
        getMachines(),
        getStatus().catch(() => null),
      ]);
      setIncidents(incs.incidents);
      setMachines(ms);
      if (st) setSysStatus(st);
      setSelectedMachine((prev) => {
        if (prev) return prev;
        const needy = ms.find((m) => m.status !== "HEALTHY");
        return needy?.machine_id ?? ms[0]?.machine_id ?? "";
      });
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useLiveRefresh(load, ["incident", "simulator"]);

  useEffect(() => {
    if (highlightParam && incidents?.some((i) => i.incident_id === highlightParam)) {
      setSelectedIncidentId(highlightParam);
      setFilterTab("ALL");
    }
  }, [highlightParam, incidents]);


  const list = incidents ?? [];

  const filteredIncidents = useMemo(() => {
    const q = query.trim().toLowerCase();
    return list.filter((i) => {
      if (filterTab === "OPEN" && i.status !== "OPEN") return false;
      if (filterTab === "DONE" && i.status === "OPEN") return false;
      if (severityFilter && i.severity !== severityFilter) return false;
      if (q) {
        const hay = `${i.hostname} ${i.primary_cause} ${i.primary_category ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [list, filterTab, severityFilter, query]);

  const activeIncident = useMemo(() => {
    if (selectedIncidentId) {
      const found = filteredIncidents.find((i) => i.incident_id === selectedIncidentId);
      if (found) return found;
    }
    return filteredIncidents[0] ?? null;
  }, [filteredIncidents, selectedIncidentId]);

  const handleRunDiagnosis = async (machineId = selectedMachine) => {
    if (!machineId) return;
    setRunningMachineId(machineId);
    setBusyRun(true);
    setError(null);
    try {
      const inc = await analyzeIncident(machineId);
      await load();
      setSelectedIncidentId(inc.incident_id);
      setFilterTab("ALL");
      setSeverityFilter("");
      setQuery("");
      pushToast({
        tone: "success",
        title: "Investigation complete",
        message: `${inc.hostname}: ${inc.primary_cause}`,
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
      const msg = e instanceof Error ? e.message : String(e);
      pushToast({ tone: "error", title: "Action failed", message: msg });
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
      const msg = e instanceof Error ? e.message : String(e);
      pushToast({ tone: "error", title: "Resolve failed", message: msg });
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
        setSelectedIncidentId(fresh.incident_id);
      } else {
        await load();
      }
      pushToast({
        tone: "success",
        title: "Simulation mode enabled",
        message: "You can now approve simulated actions. Real servers remain protected.",
      });
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      pushToast({ tone: "error", title: "Mode switch failed", message: msg });
    } finally {
      setBusyMode(false);
    }
  };

  const runningHost = machines.find((m) => m.machine_id === runningMachineId)?.hostname ?? runningMachineId;

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      {/* Header & Run Bar */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">
            {isInvestigationView ? "AI Investigation" : "Incidents"}
          </h1>
          <p className="prose-measure mt-1 text-sm text-slate-600">
            {isInvestigationView
              ? "Inspect step-by-step investigation progress, plain-language tool activity, and structured AI findings."
              : "Review structured incident reports, related alerts, recommended actions, and chronological activity."}
          </p>
        </div>

        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          <select
            aria-label="Choose a server to investigate"
            value={selectedMachine}
            onChange={(e) => setSelectedMachine(e.target.value)}
            disabled={machines.length === 0 || busyRun}
            className="min-w-0 max-w-full flex-1 rounded-md border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 sm:flex-none"
          >
            {machines.length === 0 && <option value="">No servers registered</option>}
            {machines.map((m) => (
              <option key={m.machine_id} value={m.machine_id}>
                {m.hostname} — {m.status === "HEALTHY" ? "Healthy" : m.status} ({m.data_source === "REAL" ? "Real" : "Simulated"})
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => handleRunDiagnosis()}
            disabled={busyRun || !selectedMachine}
            className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <span>{busyRun ? "Investigating…" : "New Investigation"}</span>
          </button>
        </div>
      </div>

      {error && <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />}

      {/* Live Investigation Progress */}
      {busyRun && (
        <InvestigationProgressPanel
          isRunning
          runningHostname={runningHost}
          runningMachineId={runningMachineId}
        />
      )}

      {/* Loading skeleton */}
      {!incidents && !error && (
        <div className="grid gap-6 lg:grid-cols-[20rem_1fr]">
          <div className="h-80 animate-pulse rounded-lg border border-slate-200 bg-white" />
          <div className="h-96 animate-pulse rounded-lg border border-slate-200 bg-white" />
        </div>
      )}

      {/* Empty State */}
      {incidents && list.length === 0 && !busyRun && (
        <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center">
          <h2 className="text-base font-semibold text-slate-900">No incident investigations yet</h2>
          <p className="mx-auto mt-1.5 max-w-lg text-sm leading-relaxed text-slate-600">
            {machines.length > 0
              ? 'Select a server above and click "New Investigation" to generate a structured AI investigation report.'
              : "Connect a monitoring agent or start a practice scenario in Monitoring & Lab first."}
          </p>
          {machines.length === 0 && (
            <Link
              href="/simulator"
              className="mt-4 inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800"
            >
              <span>Open Monitoring &amp; Lab</span>
              <ArrowRightIcon className="h-3.5 w-3.5" />
            </Link>
          )}
        </div>
      )}

      {/* Master-Detail Layout */}
      {incidents && list.length > 0 && (
        <div className="grid min-w-0 gap-6 lg:grid-cols-[20rem_minmax(0,1fr)] lg:items-start">
          {/* Left: Searchable & Filterable Incident List */}
          <aside className="min-w-0 rounded-lg border border-slate-200 bg-white">
            <div className="space-y-2.5 border-b border-slate-200 p-3.5">
              <div className="relative">
                <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  ref={searchRef}
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search  ( / )"
                  aria-label="Search incidents"
                  className="w-full rounded-md border border-slate-300 bg-white py-1.5 pl-9 pr-3 text-xs text-slate-900 placeholder:text-slate-400"
                />
              </div>

              <div className="flex items-center gap-2">
                <div role="tablist" aria-label="Filter by status" className="grid flex-1 grid-cols-3 gap-1 rounded-md bg-slate-100 p-0.5 text-xs font-medium">
                  {(
                    [
                      ["ALL", `All (${list.length})`],
                      ["OPEN", "Open"],
                      ["DONE", "Handled"],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      role="tab"
                      type="button"
                      aria-selected={filterTab === val}
                      onClick={() => setFilterTab(val)}
                      className={`rounded px-2 py-1 text-center transition-colors ${
                        filterTab === val ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <select
                  aria-label="Filter by severity"
                  value={severityFilter}
                  onChange={(e) => setSeverityFilter(e.target.value)}
                  className="rounded-md border border-slate-300 bg-white px-2 py-1 text-xs text-slate-700"
                >
                  <option value="">All sev</option>
                  <option value="CRITICAL">Critical</option>
                  <option value="WARNING">Warning</option>
                  <option value="INFO">Normal</option>
                </select>
              </div>
            </div>

            {filteredIncidents.length === 0 ? (
              <div className="p-5 text-center text-xs text-slate-500">
                <p>No incidents match your filters.</p>
                {(query || severityFilter || filterTab !== "ALL") && (
                  <button
                    type="button"
                    onClick={() => {
                      setQuery("");
                      setSeverityFilter("");
                      setFilterTab("ALL");
                    }}
                    className="mt-2 font-medium text-blue-700 hover:underline"
                    style={{ minHeight: "auto" }}
                  >
                    Reset filters
                  </button>
                )}
              </div>
            ) : (
              <ul className="max-h-[36rem] divide-y divide-slate-100 overflow-y-auto">
                {filteredIncidents.map((inc) => {
                  const selected = activeIncident?.incident_id === inc.incident_id;
                  const st = humanizeIncidentStatus(inc.status);
                  const sev = humanizeSeverity(inc.severity);
                  return (
                    <li key={inc.incident_id}>
                      <button
                        type="button"
                        onClick={() => setSelectedIncidentId(inc.incident_id)}
                        className={`w-full px-4 py-3.5 text-left transition-colors ${
                          selected ? "bg-slate-900 text-white" : "hover:bg-slate-50"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <div className="flex min-w-0 items-center gap-2">
                            <span
                              aria-hidden
                              className={`h-2 w-2 shrink-0 rounded-full ${
                                selected ? "bg-white" : sev.dot
                              }`}
                            />
                            <span className={`truncate text-sm font-semibold ${selected ? "text-white" : "text-slate-900"}`}>
                              {inc.hostname}
                            </span>
                          </div>
                          <span
                            className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                              selected ? "bg-white/20 text-white" : st.pill
                            }`}
                          >
                            {st.label}
                          </span>
                        </div>
                        <p className={`mt-1.5 line-clamp-2 text-xs leading-relaxed ${selected ? "text-slate-200" : "text-slate-600"}`}>
                          {inc.primary_cause}
                        </p>
                        <p className={`mt-1.5 text-[11px] ${selected ? "text-slate-300" : "text-slate-400"}`}>
                          {formatRelativeTime(inc.created_at)} · {inc.data_source === "REAL" ? "Real" : "Simulated"}
                        </p>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </aside>

          {/* Right: Structured Interactive Incident Detail View */}
          {activeIncident ? (
            <IncidentDetailView
              incident={activeIncident}
              sysStatus={sysStatus}
              machines={machines}
              defaultTab={isInvestigationView ? "progress" : "report"}
              busyResolve={busyResolve}
              busyRun={busyRun}
              busyMode={busyMode}
              onApproveStep={(inc, step) => setConfirmStep({ inc, step })}
              onResolveIncident={handleResolveIncident}
              onDiagnoseMachine={handleRunDiagnosis}
              onEnableSimMode={handleEnableSimMode}
            />
          ) : (
            <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center text-sm text-slate-500">
              Select an incident from the list to view its structured investigation report and actions.
            </div>
          )}
        </div>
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

export default function IncidentsPage() {
  return (
    <Suspense
      fallback={
        <main className="mx-auto max-w-6xl p-4 sm:p-8">
          <div className="h-10 w-48 animate-pulse rounded bg-slate-200" />
        </main>
      }
    >
      <IncidentsContent />
    </Suspense>
  );
}
