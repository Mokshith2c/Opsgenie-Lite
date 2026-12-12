"use client";
import { useLiveRefresh } from "../../components/LiveProvider";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useMemo, useRef, useState } from "react";
import ConfirmDialog from "../../components/ConfirmDialog";
import ExpandableSection from "../../components/ExpandableSection";
import FeedbackBanner from "../../components/FeedbackBanner";
import { ArrowRightIcon, CheckCircleIcon, FlaskIcon } from "../../components/Icons";
import InfoTooltip from "../../components/InfoTooltip";
import { useToast } from "../../components/ToastProvider";
import TopologyMap from "../../components/TopologyMap";
import {
  FAULT_INFO,
  formatExactTimestamp,
  formatRelativeTime,
  humanizeAction,
  humanizeAuditEntry,
  humanizeExecutionMode,
  humanizeFault,
  humanizeOperatingMode,
  humanizeRisk,
  ROLE_LABELS,
} from "../../lib/humanize";
import {
  getMachines,
  Health,
  analyzeIncident,
  getAuditLogs,
  getSimulatorStatus,
  injectSimulatorFault,
  remediateSimulator,
  resetSimulator,
  setSimulatorMode,
  SimulatorStatus,
  startSimulator,
  stepSimulator,
  stopSimulator,
} from "../../services/api";

// Interval requested when the operator starts auto-run; the running interval shown comes from the backend.
const AUTO_RUN_SECONDS = 3;

// Target servers come from the backend (fault_default_targets), not from this file.
const GUIDED_SCENARIOS = [
  {
    id: "cooling_failure",
    title: "Rack Cooling Failure",
    description: "Overheats both servers in Rack A while cooling fans spin at max speed.",
  },
  {
    id: "cascading_db_slowdown",
    title: "Database Bottleneck",
    description: "Slows down the database and causes heavy load across API, Web, and Worker.",
  },
  {
    id: "disk_failing",
    title: "Failing Disk Drive",
    description: "Triggers rising disk read/write errors and slow I/O on the database server.",
  },
  {
    id: "fan_failure",
    title: "Server Fan Failure",
    description: "Stops the cooling fan on one server so only that server overheats.",
  },
];

export default function SimulatorPage() {
  const router = useRouter();
  const { pushToast } = useToast();
  const [sim, setSim] = useState<SimulatorStatus | null>(null);
  const [audit, setAudit] = useState<{ ts: string; actor: string; action: string; detail: Record<string, unknown> }[]>([]);
  const [targetNode, setTargetNode] = useState("");
  const [faultType, setFaultType] = useState("cascading_db_slowdown");
  const [health, setHealth] = useState<Health[]>([]);
  const faultTypeRef = useRef(faultType);
  faultTypeRef.current = faultType;
  const [actionId, setActionId] = useState("throttle_batch_job");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [confirmRemediation, setConfirmRemediation] = useState(false);
  const [scenarioReadyNode, setScenarioReadyNode] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [s, a, ms] = await Promise.all([getSimulatorStatus(), getAuditLogs(), getMachines().catch(() => [] as Health[])]);
      setSim(s);
      setHealth(ms);
      setTargetNode((cur) => cur || s.fault_default_targets[faultTypeRef.current] || s.topology[0]?.machine_id || "");
      setAudit(a.logs);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useLiveRefresh(load, ["simulator", "alert"]);

  const runAction = async (key: string, fn: () => Promise<unknown>, successMsg: string) => {
    setBusyAction(key);
    try {
      await fn();
      pushToast({ tone: "success", message: successMsg });
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Action failed", message: msg });
    } finally {
      setBusyAction(null);
    }
  };

  const runGuidedScenario = async (scenario: (typeof GUIDED_SCENARIOS)[number]) => {
    setBusyAction(`scenario-${scenario.id}`);
    setScenarioReadyNode(null);
    try {
      const node = sim?.fault_default_targets[scenario.id];
      if (!sim || !node) throw new Error("Simulator status not loaded yet; please retry.");
      const warmup = sim.baseline_min_samples;
      if (sim.tick_count < warmup) {
        await stepSimulator(Math.max(warmup - sim.tick_count, 1));
      }
      await injectSimulatorFault(node, scenario.id, 1.0);
      await stepSimulator(12);
      setTargetNode(node);
      setFaultType(scenario.id);
      setScenarioReadyNode(node);
      pushToast({
        tone: "success",
        title: `${scenario.title} active`,
        message: `Triggered on ${node}. You can now inspect Alerts or run an AI investigation.`,
      });
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Scenario failed", message: msg });
    } finally {
      setBusyAction(null);
    }
  };

  const handleDiagnoseNode = async (machineId: string) => {
    setBusyAction(`diag-${machineId}`);
    try {
      const inc = await analyzeIncident(machineId);
      pushToast({
        tone: "success",
        title: "Investigation complete",
        message: `Structured report ready for ${inc.hostname}.`,
      });
      router.push(`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Investigation failed", message: msg });
      setBusyAction(null);
    }
  };

  const handleRemediate = async () => {
    setBusyAction("remediate");
    try {
      const res = await remediateSimulator(targetNode, actionId, true);
      const sd = res.safety_decision as { execution_mode: string; reason: string };
      const msg = (res.message as string) || sd.reason;
      pushToast({
        tone: res.executed ? "success" : "info",
        title: humanizeExecutionMode(sd.execution_mode),
        message: msg,
      });
      setConfirmRemediation(false);
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Remediation failed", message: msg });
    } finally {
      setBusyAction(null);
    }
  };

  const racks = useMemo(() => {
    if (!sim) return [];
    const grouped = new Map<string, SimulatorStatus["topology"]>();
    sim.topology.forEach((node) => {
      const arr = grouped.get(node.rack) ?? [];
      arr.push(node);
      grouped.set(node.rack, arr);
    });
    return Array.from(grouped.entries()).sort(([a], [b]) => a.localeCompare(b));
  }, [sim]);

  const modeInfo = sim ? humanizeOperatingMode(sim.operating_mode) : null;

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      {/* Header & Top Controls */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Monitoring &amp; Lab</h1>
          <p className="prose-measure mt-1 text-sm text-slate-600">
            Explore live health and test realistic failure scenarios on virtual data center servers. Every fix is simulated; real machines remain untouched.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          {sim?.running ? (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => runAction("stop", () => stopSimulator(), "Paused automatic readings.")}
              className="rounded-md bg-amber-700 px-3.5 py-2 font-medium text-white hover:bg-amber-800 disabled:opacity-50"
            >
              Pause Auto-Run
            </button>
          ) : (
            <button
              type="button"
              disabled={busyAction !== null}
              onClick={() => runAction("start", () => startSimulator(AUTO_RUN_SECONDS), `Started automatic readings every ${AUTO_RUN_SECONDS} seconds.`)}
              className="rounded-md bg-emerald-700 px-3.5 py-2 font-medium text-white hover:bg-emerald-800 disabled:opacity-50"
            >
              Start Auto-Run ({AUTO_RUN_SECONDS}s)
            </button>
          )}
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() => runAction("step1", () => stepSimulator(1), "Generated 1 new reading for all virtual servers.")}
            className="rounded-md border border-slate-300 bg-white px-3 py-2 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Step 1 Reading
          </button>
          <button
            type="button"
            disabled={busyAction !== null}
            onClick={() =>
              runAction(
                "step20",
                () => stepSimulator(sim?.baseline_min_samples ?? 1),
                `Generated ${sim?.baseline_min_samples ?? 1} normal readings so automatic detection is ready.`,
              )
            }
            className="rounded-md border border-slate-300 bg-white px-3 py-2 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
          >
            Warm Up Baseline ({sim?.baseline_min_samples ?? "…"})
          </button>
          <button
            type="button"
            disabled={busyAction !== null || (sim?.active_faults.length ?? 0) === 0}
            title={
              (sim?.active_faults.length ?? 0) === 0
                ? "No active simulated problems to clear"
                : "Clear all active simulated problems"
            }
            onClick={() => setConfirmReset(true)}
            className="rounded-md border border-red-200 bg-red-50 px-3 py-2 font-medium text-red-800 hover:bg-red-100 disabled:opacity-40"
          >
            Clear Problems
          </button>
        </div>
      </div>

      {error && <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />}

      {scenarioReadyNode && (
        <FeedbackBanner
          tone="info"
          message={`Scenario is now running on ${scenarioReadyNode}.`}
          action={
            <div className="flex items-center gap-2">
              <Link
                href="/alerts"
                className="rounded bg-white px-2.5 py-1 text-xs font-medium text-slate-800 ring-1 ring-slate-300 hover:bg-slate-50"
              >
                Review Alerts
              </Link>
              <button
                type="button"
                onClick={() => handleDiagnoseNode(scenarioReadyNode)}
                disabled={busyAction !== null}
                className="inline-flex items-center gap-1 rounded bg-slate-900 px-3 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
              >
                <span>
                  {busyAction === `diag-${scenarioReadyNode}`
                    ? "Investigating…"
                    : `Investigate ${scenarioReadyNode}`}
                </span>
                <ArrowRightIcon className="h-3 w-3" />
              </button>
            </div>
          }
          onDismiss={() => setScenarioReadyNode(null)}
        />
      )}

      {/* Loading skeleton */}
      {!sim && !error && (
        <div className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-24 animate-pulse rounded-lg border border-slate-200 bg-white" />
            ))}
          </div>
          <div className="h-56 animate-pulse rounded-lg border border-slate-200 bg-white" />
        </div>
      )}

      {/* Status Summary Strip */}
      {sim && (
        <div className="grid gap-4 sm:grid-cols-3">
          <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
            <p className="text-xs font-medium text-slate-500">Simulation Status</p>
            <p className="mt-1.5 text-base font-semibold text-slate-900">
              {sim.running ? `Auto-running every ${sim.interval_seconds}s` : "Paused (manual step)"}
            </p>
            <p className="mt-1 text-xs text-slate-500">{sim.tick_count} readings generated so far</p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
            <div className="flex items-center gap-1">
              <p className="text-xs font-medium text-slate-500">Active Simulated Problems</p>
              <InfoTooltip
                label="Baseline Warmup"
                explanation={`The anomaly detector learns normal behavior after ${sim.baseline_min_samples} readings before flagging sudden metric spikes.`}
              />
            </div>
            <p className="mt-1.5 text-base font-semibold text-slate-900">
              {sim.active_faults.length === 0
                ? "None — all virtual servers healthy"
                : `${sim.active_faults.length} problem${sim.active_faults.length === 1 ? "" : "s"} active`}
            </p>
            <p className="mt-1 text-xs text-slate-500">
              {sim.tick_count < sim.baseline_min_samples
                ? `Baseline warmup: ${sim.tick_count}/${sim.baseline_min_samples} readings`
                : "Normal baseline ready"}
            </p>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
            <div className="flex items-start justify-between gap-2">
              <div>
                <p className="text-xs font-medium text-slate-500">Safety Posture</p>
                <p className="mt-1.5 text-base font-semibold text-slate-900">{modeInfo?.title ?? sim.operating_mode}</p>
              </div>
              <button
                type="button"
                disabled={busyAction !== null}
                onClick={() => {
                  const nextMode = sim.operating_mode === "observe" ? "simulate" : "observe";
                  runAction(
                    "mode",
                    () => setSimulatorMode(nextMode),
                    nextMode === "simulate"
                      ? "Test lab mode enabled. You can approve simulated fixes."
                      : "Switched back to View-only mode."
                  );
                }}
                className="shrink-0 rounded border border-slate-300 bg-slate-50 px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-50"
              >
                {sim.operating_mode === "observe" ? "Enable Lab Mode" : "View-Only"}
              </button>
            </div>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">{modeInfo?.description}</p>
          </div>
        </div>
      )}

      {/* Quick Practice Scenarios */}
      <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
        <div className="flex items-center gap-2">
          <FlaskIcon className="h-4 w-4 text-slate-500" />
          <h2 className="text-base font-semibold text-slate-900">Quick Practice Scenarios (1-Click)</h2>
        </div>
        <p className="prose-measure mt-1 text-xs leading-relaxed text-slate-500">
          Pick any realistic problem below. The lab automatically prepares baseline history, triggers the fault, and generates alerts.
        </p>

        <div className="mt-4 grid gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          {GUIDED_SCENARIOS.map((sc) => {
            const busy = busyAction === `scenario-${sc.id}`;
            return (
              <button
                key={sc.id}
                type="button"
                disabled={busyAction !== null}
                onClick={() => runGuidedScenario(sc)}
                className="flex flex-col justify-between rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-left transition-colors hover:border-slate-400 hover:bg-white disabled:opacity-50"
              >
                <div>
                  <p className="text-sm font-semibold text-slate-900">{sc.title}</p>
                  <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{sc.description}</p>
                </div>
                <span className="mt-3 inline-flex items-center gap-1 text-xs font-medium text-blue-700">
                  <span>{busy ? "Setting up scenario…" : "Run scenario"}</span>
                  <ArrowRightIcon className="h-3.5 w-3.5" />
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* Virtual Data Center Rack Map */}
      {sim && (
        <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
          <h2 className="text-base font-semibold text-slate-900">Virtual Data Center Map (by Rack)</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            Click any server to select it for manual testing below. Servers in the same rack share cooling.
          </p>

          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50/50 p-3">
            <TopologyMap
              topology={sim.topology}
              faults={sim.active_faults}
              health={health}
              selectedId={targetNode}
              onSelect={setTargetNode}
            />
          </div>

          <div className="mt-4 grid gap-4 md:grid-cols-3">
            {racks.map(([rackName, nodes]) => (
              <div key={rackName} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3.5">
                <p className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-500">
                  {rackName.replace("-", " ")}
                </p>
                <div className="space-y-2.5">
                  {nodes.map((node) => {
                    const fault = sim.active_faults.find((f) => f.machine_id === node.machine_id);
                    const isSelected = targetNode === node.machine_id;
                    return (
                      <div
                        key={node.machine_id}
                        onClick={() => setTargetNode(node.machine_id)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            e.preventDefault();
                            setTargetNode(node.machine_id);
                          }
                        }}
                        className={`cursor-pointer rounded-md border p-3 text-xs transition-colors ${
                          fault
                            ? "border-red-300 bg-red-50/60"
                            : isSelected
                              ? "border-blue-500 bg-white ring-1 ring-blue-500"
                              : "border-slate-200 bg-white hover:border-slate-300"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-900">{node.hostname}</span>
                          <span className="text-[11px] text-slate-500">
                            {ROLE_LABELS[node.role] ?? node.role}
                          </span>
                        </div>
                        <p className="mt-1 text-slate-500">
                          {node.depends_on.length > 0
                            ? `Depends on: ${node.depends_on.join(", ")}`
                            : "No upstream dependencies"}
                        </p>

                        {fault ? (
                          <div className="mt-2.5 flex items-center justify-between gap-2 rounded bg-red-100/80 px-2.5 py-1.5 text-red-900">
                            <span className="font-medium">{humanizeFault(fault.fault_type).label}</span>
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleDiagnoseNode(node.machine_id);
                              }}
                              disabled={busyAction !== null}
                              className="rounded bg-red-800 px-2.5 py-0.5 text-[11px] font-medium text-white hover:bg-red-900"
                              style={{ minHeight: "auto" }}
                            >
                              {busyAction === `diag-${node.machine_id}` ? "…" : "Investigate"}
                            </button>
                          </div>
                        ) : (
                          <p className="mt-2 inline-flex items-center gap-1 text-[11px] text-emerald-700">
                            <CheckCircleIcon className="h-3 w-3" />
                            <span>Operating normally</span>
                          </p>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>

          {/* Manual Fault & Fix Testing */}
          <div className="mt-6 grid gap-4 border-t border-slate-200 pt-5 md:grid-cols-2">
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
              <h3 className="text-sm font-semibold text-slate-900">Simulate a Specific Problem</h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                {FAULT_INFO[faultType]?.summary ?? "Choose a server and problem type."}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <select
                  aria-label="Target virtual server"
                  value={targetNode}
                  onChange={(e) => setTargetNode(e.target.value)}
                  className="w-full min-w-0 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-slate-800 sm:w-auto"
                >
                  {sim.topology.map((n) => (
                    <option key={n.machine_id} value={n.machine_id}>
                      {n.hostname} ({ROLE_LABELS[n.role] ?? n.role})
                    </option>
                  ))}
                </select>
                <select
                  aria-label="Problem to simulate"
                  value={faultType}
                  onChange={(e) => setFaultType(e.target.value)}
                  className="w-full min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-slate-800 sm:w-auto"
                >
                  {sim.available_faults.map((f) => (
                    <option key={f} value={f}>
                      {humanizeFault(f).label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() =>
                    runAction(
                      "inject",
                      async () => {
                        await injectSimulatorFault(targetNode, faultType, 1.0);
                        await stepSimulator(2);
                      },
                      `Simulated "${humanizeFault(faultType).label}" on ${targetNode} and generated 2 readings.`
                    )
                  }
                  className="rounded-md bg-red-600 px-3.5 py-1.5 font-medium text-white hover:bg-red-700 disabled:opacity-50"
                >
                  {busyAction === "inject" ? "Simulating…" : "Inject Problem"}
                </button>
              </div>
            </div>

            <div className="rounded-lg border border-slate-200 bg-slate-50 p-4">
              <h3 className="text-sm font-semibold text-slate-900">Test a Fix Action on {targetNode}</h3>
              <p className="mt-1 text-xs leading-relaxed text-slate-600">
                {humanizeAction(actionId).hint}{" "}
                {sim.operating_mode === "observe" && (
                  <span className="text-amber-800">
                    (Currently in View-only mode — enable Lab Mode above to apply simulated fixes.)
                  </span>
                )}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <select
                  aria-label="Fix action to test"
                  value={actionId}
                  onChange={(e) => setActionId(e.target.value)}
                  className="w-full min-w-0 flex-1 rounded-md border border-slate-300 bg-white px-2.5 py-1.5 text-slate-800 sm:w-auto"
                >
                  {Object.keys(sim.action_catalog).map((a) => (
                    <option key={a} value={a}>
                      {humanizeAction(a).label} ({humanizeRisk(sim.action_catalog[a].risk).label})
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  disabled={busyAction !== null}
                  onClick={() => setConfirmRemediation(true)}
                  className="rounded-md bg-slate-900 px-3.5 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {busyAction === "remediate" ? "Applying…" : "Review Simulated Action"}
                </button>
              </div>
            </div>
          </div>
        </section>
      )}

      {/* Expandable Activity Log */}
      <ExpandableSection
        title={`Recent Lab & Safety Activity (${audit.length})`}
        subtitle="Chronological audit trail of simulator actions, alerts, and safety checks"
      >
        <div className="max-h-72 divide-y divide-slate-100 overflow-y-auto text-xs">
          {audit.length === 0 ? (
            <p className="py-2 text-slate-500">No activity recorded yet.</p>
          ) : (
            audit.map((l, i) => (
              <div key={i} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                <span className="text-slate-800">{humanizeAuditEntry(l.actor, l.action, l.detail)}</span>
                <span className="text-slate-400" title={formatExactTimestamp(l.ts)}>
                  {formatRelativeTime(l.ts)}
                </span>
              </div>
            ))
          )}
        </div>
      </ExpandableSection>

      <ConfirmDialog
        open={confirmRemediation}
        title={`Apply "${humanizeAction(actionId).label}"?`}
        description={`This requires your approval and changes simulator state for ${targetNode} only. No command, notification, or ticket will affect a real system.`}
        details={[
          { label: "Target", value: `${targetNode} (simulated)` },
          { label: "Action", value: humanizeAction(actionId).hint },
          { label: "Risk", value: humanizeRisk(sim?.action_catalog[actionId]?.risk ?? "UNKNOWN").label },
        ]}
        confirmLabel="Approve simulated action"
        busy={busyAction === "remediate"}
        onConfirm={handleRemediate}
        onCancel={() => setConfirmRemediation(false)}
      />
      <ConfirmDialog
        open={confirmReset}
        title="Clear all simulated problems?"
        description="This will remove every active fault from the 5 virtual servers so they return to normal operation."
        confirmLabel="Clear All Problems"
        tone="danger"
        busy={busyAction === "reset"}
        onConfirm={async () => {
          await runAction("reset", () => resetSimulator(), "All simulated problems cleared.");
          setScenarioReadyNode(null);
          setConfirmReset(false);
        }}
        onCancel={() => setConfirmReset(false)}
      />
    </main>
  );
}
