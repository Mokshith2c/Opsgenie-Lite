"use client";
import { useLiveRefresh } from "../components/LiveProvider";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useMemo, useRef, useState } from "react";
import { useKeyboardShortcut } from "../lib/useKeyboardShortcut";
import FeedbackBanner from "../components/FeedbackBanner";
import {
  AlertTriangleIcon,
  ArrowRightIcon,
  CheckCircleIcon,
  ClockIcon,
  FlaskIcon,
  SearchIcon,
  ServerIcon,
  StethoscopeIcon,
} from "../components/Icons";
import MachineTable from "../components/MachineTable";
import { useToast } from "../components/ToastProvider";
import {
  formatRelativeTime,
  humanizeAuditEntry,
  humanizeIncidentStatus,
  humanizeSeverity,
} from "../lib/humanize";
import {
  analyzeIncident,
  getAuditLogs,
  getIncidents,
  getMachines,
  getStatus,
  Health,
  IncidentRecord,
  SystemStatus,
} from "../services/api";

export default function DashboardPage() {
  const searchRef = useRef<HTMLInputElement>(null);
  useKeyboardShortcut("/", (e) => {
    e.preventDefault();
    searchRef.current?.focus();
  });
  const router = useRouter();
  const { pushToast } = useToast();
  const [machines, setMachines] = useState<Health[] | null>(null);
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [recentIncidents, setRecentIncidents] = useState<IncidentRecord[]>([]);
  const [auditLogs, setAuditLogs] = useState<{ ts: string; actor: string; action: string; detail: Record<string, unknown> }[]>([]);
  const [sourceFilter, setSourceFilter] = useState<"ALL" | "REAL" | "SIMULATED">("ALL");
  const [healthFilter, setHealthFilter] = useState<"ALL" | "ATTENTION" | "HEALTHY">("ALL");
  const [query, setQuery] = useState("");
  const [diagnosingId, setDiagnosingId] = useState<string | null>(null);
  const [showConnectModal, setShowConnectModal] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getMachines()
      .then((d) => {
        setMachines(d);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    getStatus().then(setStatus).catch(() => {});
    getIncidents()
      .then((res) => setRecentIncidents(res.incidents.slice(0, 4)))
      .catch(() => {});
    getAuditLogs()
      .then((res) => setAuditLogs(res.logs.slice(0, 6)))
      .catch(() => {});
  }, []);

  useLiveRefresh(load, ["metric", "alert", "incident", "simulator"]);

  const handleDiagnose = async (machineId: string) => {
    setDiagnosingId(machineId);
    setError(null);
    try {
      const inc = await analyzeIncident(machineId);
      pushToast({
        tone: "success",
        title: "Investigation complete",
        message: `${inc.hostname}: ${inc.primary_cause}`,
      });
      router.push(`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Investigation failed", message: msg });
      setDiagnosingId(null);
    }
  };

  const filtered = useMemo(() => {
    if (!machines) return [];
    const q = query.trim().toLowerCase();
    return machines.filter((m) => {
      if (sourceFilter !== "ALL" && m.data_source !== sourceFilter) return false;
      if (healthFilter === "ATTENTION" && m.status === "HEALTHY") return false;
      if (healthFilter === "HEALTHY" && m.status !== "HEALTHY") return false;
      if (q) {
        const haystack = `${m.hostname} ${m.platform} ${m.reasons.join(" ")}`.toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [machines, sourceFilter, healthFilter, query]);

  const healthyCount = machines?.filter((m) => m.status === "HEALTHY").length ?? 0;
  const attentionCount = machines?.filter((m) => m.status !== "HEALTHY").length ?? 0;
  const criticalCount = machines?.filter((m) => m.status === "CRITICAL").length ?? 0;
  const openAlertsCount = status?.open_alerts ?? 0;
  const openIncidentsCount = status?.open_incidents ?? 0;

  const overallHealth = !machines
    ? { label: "Checking…", tone: "text-slate-700", badge: "bg-slate-100 text-slate-700" }
    : machines.length === 0
      ? { label: "No servers", tone: "text-slate-700", badge: "bg-slate-100 text-slate-700" }
      : criticalCount > 0
        ? { label: "Critical", tone: "text-red-700", badge: "bg-red-50 text-red-800 border-red-200" }
        : attentionCount > 0 || openAlertsCount > 0
          ? { label: "Degraded", tone: "text-amber-800", badge: "bg-amber-50 text-amber-800 border-amber-200" }
          : { label: "Healthy", tone: "text-emerald-700", badge: "bg-emerald-50 text-emerald-800 border-emerald-200" };

  return (
    <main className="mx-auto max-w-6xl space-y-8 p-4 sm:p-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Dashboard</h1>
          <p className="mt-1 text-sm text-slate-600" aria-live="polite">
            {!machines
              ? error
                ? "Unable to reach the monitoring server."
                : "Checking server status…"
              : machines.length === 0
                ? "No servers are connected yet."
                : attentionCount === 0
                  ? `All ${machines.length} monitored server${machines.length === 1 ? "" : "s"} are operating normally.`
                  : `${machines.length} server${machines.length === 1 ? "" : "s"} monitored · ${attentionCount} need${attentionCount === 1 ? "s" : ""} attention`}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <button
            type="button"
            onClick={() => setShowConnectModal(true)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            <ServerIcon className="h-4 w-4 text-slate-500" />
            <span>Connect Server</span>
          </button>
          <Link
            href="/investigation"
            className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            <StethoscopeIcon className="h-4 w-4" />
            <span>AI Investigation</span>
          </Link>
        </div>
      </div>

      {error && (
        <FeedbackBanner
          tone="error"
          message={`Cannot load servers: ${error}. Make sure the backend service is running and your API key matches.`}
          onDismiss={() => setError(null)}
        />
      )}

      {/* Key Operational Summary (4 essential signals) */}
      <section aria-label="System overview" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
          <p className="text-xs font-medium text-slate-500">System Health</p>
          <div className="mt-2 flex items-baseline justify-between gap-2">
            <p className={`text-xl font-semibold ${overallHealth.tone}`}>{overallHealth.label}</p>
            {machines && machines.length > 0 && (
              <span className="text-xs text-slate-500">
                {healthyCount}/{machines.length} healthy
              </span>
            )}
          </div>
        </div>

        <Link
          href="/alerts"
          className="rounded-lg border border-slate-200 bg-white p-4 transition-colors hover:border-slate-300 sm:p-5"
        >
          <p className="text-xs font-medium text-slate-500">Active Alerts</p>
          <div className="mt-2 flex items-baseline justify-between gap-2">
            <p className={`text-xl font-semibold ${openAlertsCount > 0 ? "text-amber-800" : "text-slate-900"}`}>
              {status ? openAlertsCount : "—"}
            </p>
            <span className="text-xs font-medium text-blue-700">Review &rarr;</span>
          </div>
        </Link>

        <Link
          href="/incidents"
          className="rounded-lg border border-slate-200 bg-white p-4 transition-colors hover:border-slate-300 sm:p-5"
        >
          <p className="text-xs font-medium text-slate-500">Open Incidents</p>
          <div className="mt-2 flex items-baseline justify-between gap-2">
            <p className={`text-xl font-semibold ${openIncidentsCount > 0 ? "text-slate-900" : "text-slate-900"}`}>
              {status ? openIncidentsCount : "—"}
            </p>
            <span className="text-xs font-medium text-blue-700">Triage &rarr;</span>
          </div>
        </Link>

        <div className="rounded-lg border border-slate-200 bg-white p-4 sm:p-5">
          <p className="text-xs font-medium text-slate-500">Critical Issues</p>
          <div className="mt-2 flex items-baseline justify-between gap-2">
            <p className={`text-xl font-semibold ${criticalCount > 0 ? "text-red-700" : "text-slate-900"}`}>
              {machines ? criticalCount : "—"}
            </p>
            <span className="text-xs text-slate-500">
              {criticalCount > 0 ? "Immediate attention" : "None detected"}
            </span>
          </div>
        </div>
      </section>

      {/* Actionable Status Callout */}
      {machines && machines.length > 0 && (attentionCount > 0 || openAlertsCount > 0) && (
        <div
          className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border px-4 py-3.5 ${
            criticalCount > 0 ? "border-red-200 bg-red-50/70" : "border-amber-200 bg-amber-50/70"
          }`}
        >
          <div className="flex items-center gap-2.5 text-sm">
            <AlertTriangleIcon className={`h-5 w-5 shrink-0 ${criticalCount > 0 ? "text-red-600" : "text-amber-600"}`} />
            <span className="text-slate-800">
              <strong>
                {attentionCount > 0
                  ? `${attentionCount} server${attentionCount === 1 ? "" : "s"} need attention`
                  : "Active alerts reported"}
              </strong>
              {openAlertsCount > 0 ? ` · ${openAlertsCount} open alert${openAlertsCount === 1 ? "" : "s"}` : ""}
              {". Click "}
              <span className="font-medium">Investigate</span>
              {" on any affected server for a structured AI diagnosis."}
            </span>
          </div>
          <Link
            href="/alerts"
            className="inline-flex items-center gap-1.5 rounded-md bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-800 ring-1 ring-slate-300 hover:bg-slate-50"
          >
            <span>Review Alerts</span>
            <ArrowRightIcon className="h-3.5 w-3.5" />
          </Link>
        </div>
      )}

      {machines && machines.length > 0 && attentionCount === 0 && !openAlertsCount && (
        <div className="flex items-center gap-2.5 rounded-lg border border-emerald-200 bg-emerald-50/60 px-4 py-3 text-sm text-emerald-900">
          <CheckCircleIcon className="h-4 w-4 shrink-0 text-emerald-600" />
          <span>Everything looks good. No active alerts or resource limits exceeded.</span>
        </div>
      )}

      {/* Monitored Servers Section */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold text-slate-900">Monitored Servers</h2>
          {machines && machines.length > 0 && (
            <div className="flex flex-wrap items-center gap-2.5">
              <div className="relative min-w-[210px]">
                <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
                <input
                  ref={searchRef}
                  type="search"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search  ( / )"
                  aria-label="Search servers"
                  className="w-full rounded-md border border-slate-300 bg-white py-1.5 pl-9 pr-3 text-xs text-slate-900 placeholder:text-slate-400"
                />
              </div>

              <div role="group" aria-label="Filter by health" className="flex rounded-md border border-slate-300 bg-white p-0.5 text-xs font-medium">
                {(
                  [
                    ["ALL", "All"],
                    ["ATTENTION", `Attention (${attentionCount})`],
                    ["HEALTHY", "Healthy"],
                  ] as const
                ).map(([val, label]) => (
                  <button
                    key={val}
                    type="button"
                    aria-pressed={healthFilter === val}
                    onClick={() => setHealthFilter(val)}
                    className={`rounded px-2.5 py-1 transition-colors ${
                      healthFilter === val ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              <div role="group" aria-label="Filter by source" className="flex rounded-md border border-slate-300 bg-white p-0.5 text-xs font-medium">
                {(
                  [
                    ["ALL", "All sources"],
                    ["REAL", "Real"],
                    ["SIMULATED", "Simulated"],
                  ] as const
                ).map(([val, label]) => (
                  <button
                    key={val}
                    type="button"
                    aria-pressed={sourceFilter === val}
                    onClick={() => setSourceFilter(val)}
                    className={`rounded px-2.5 py-1 transition-colors ${
                      sourceFilter === val ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>

        {/* Loading skeleton */}
        {!machines && !error && (
          <div className="space-y-3">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-24 animate-pulse rounded-lg border border-slate-200 bg-white p-5" />
            ))}
          </div>
        )}

        {/* First-time empty state */}
        {machines?.length === 0 && !error && (
          <div className="rounded-lg border border-slate-200 bg-white p-6 sm:p-8">
            <h3 className="text-base font-semibold text-slate-900">Get started in under a minute</h3>
            <p className="prose-measure mt-1 text-sm text-slate-600">
              No servers are reporting right now. Practice with virtual data center servers in the Test Lab or connect a real Windows/Ubuntu machine.
            </p>
            <div className="mt-5 grid gap-4 sm:grid-cols-2">
              <div className="rounded-md border border-slate-200 bg-slate-50 p-4">
                <p className="text-sm font-semibold text-slate-900">Option 1: Try the Test Lab</p>
                <p className="mt-1 text-xs leading-relaxed text-slate-600">
                  Spin up 5 simulated servers and test realistic issues like cooling failures or database slowdowns.
                </p>
                <Link
                  href="/simulator"
                  className="mt-3 inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800"
                >
                  <FlaskIcon className="h-3.5 w-3.5" />
                  <span>Open Monitoring &amp; Lab</span>
                </Link>
              </div>
              <div className="rounded-md border border-slate-200 bg-slate-50 p-4">
                <p className="text-sm font-semibold text-slate-900">Option 2: Monitor a real machine</p>
                <p className="mt-1 text-xs leading-relaxed text-slate-600">
                  Run the lightweight monitoring agent on Windows or Ubuntu using your enrollment key.
                </p>
                <button
                  type="button"
                  onClick={() => setShowConnectModal(true)}
                  className="mt-3 inline-flex items-center gap-1.5 rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100"
                >
                  <span>View setup commands</span>
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Filtered empty state */}
        {machines && machines.length > 0 && filtered.length === 0 && (
          <div className="rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center">
            <p className="text-sm font-medium text-slate-800">No servers match your current search or filter.</p>
            <button
              type="button"
              onClick={() => {
                setQuery("");
                setHealthFilter("ALL");
                setSourceFilter("ALL");
              }}
              className="mt-3 rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Clear filters
            </button>
          </div>
        )}

        {filtered.length > 0 && (
          <MachineTable
            machines={filtered}
            allMachines={machines ?? undefined}
            onDiagnose={handleDiagnose}
            diagnosingId={diagnosingId}
          />
        )}
      </section>

      {/* Bottom 2-column Operational Context: Recent AI Investigations & Recent Activity */}
      <div className="grid gap-6 lg:grid-cols-2">
        {/* Recent AI Investigations */}
        <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <StethoscopeIcon className="h-4 w-4 text-slate-500" />
              <h2 className="text-base font-semibold text-slate-900">Recent AI Investigations</h2>
            </div>
            <Link href="/incidents" className="text-xs font-medium text-blue-700 hover:underline">
              All incidents &rarr;
            </Link>
          </div>

          {recentIncidents.length === 0 ? (
            <div className="mt-4 rounded-md border border-dashed border-slate-200 bg-slate-50 p-5 text-center">
              <p className="text-xs font-medium text-slate-700">No AI investigations run yet.</p>
              <p className="mt-1 text-xs text-slate-500">
                Select any server above or open the AI Investigation tool to inspect causes and recommendations.
              </p>
            </div>
          ) : (
            <ul className="mt-4 divide-y divide-slate-100">
              {recentIncidents.map((inc) => {
                const sev = humanizeSeverity(inc.severity);
                const st = humanizeIncidentStatus(inc.status);
                return (
                  <li key={inc.incident_id} className="py-3 first:pt-0 last:pb-0">
                    <Link
                      href={`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`}
                      className="group block rounded-md p-2 -mx-2 transition-colors hover:bg-slate-50"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-slate-900 group-hover:text-blue-700">
                            {inc.hostname}
                          </span>
                          <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${sev.pill}`}>
                            {sev.label}
                          </span>
                          <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${st.pill}`}>
                            {st.label}
                          </span>
                        </div>
                        <span className="text-slate-400">{formatRelativeTime(inc.created_at)}</span>
                      </div>
                      <p className="mt-1.5 line-clamp-1 text-sm text-slate-700">{inc.primary_cause}</p>
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        {/* Recent Activity */}
        <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
          <div className="flex items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ClockIcon className="h-4 w-4 text-slate-500" />
              <h2 className="text-base font-semibold text-slate-900">Recent Activity</h2>
            </div>
            <Link href="/simulator" className="text-xs font-medium text-blue-700 hover:underline">
              Full log &rarr;
            </Link>
          </div>

          {auditLogs.length === 0 ? (
            <div className="mt-4 rounded-md border border-dashed border-slate-200 bg-slate-50 p-5 text-center">
              <p className="text-xs font-medium text-slate-700">No recent activity recorded.</p>
              <p className="mt-1 text-xs text-slate-500">
                Alerts, investigations, and operator approvals will appear here chronologically.
              </p>
            </div>
          ) : (
            <ul className="mt-4 divide-y divide-slate-100">
              {auditLogs.map((entry, idx) => (
                <li key={`${entry.ts}-${idx}`} className="flex items-start justify-between gap-3 py-2.5 text-xs first:pt-0 last:pb-0">
                  <span className="leading-relaxed text-slate-700">
                    {humanizeAuditEntry(entry.actor, entry.action, entry.detail)}
                  </span>
                  <span className="shrink-0 text-slate-400">{formatRelativeTime(entry.ts)}</span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      {/* Connect Server Modal */}
      {showConnectModal && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4"
          role="dialog"
          aria-modal="true"
          aria-labelledby="connect-server-title"
          onClick={() => setShowConnectModal(false)}
        >
          <div
            className="w-full max-w-lg rounded-lg border border-slate-200 bg-white p-6 shadow-lg"
            onClick={(e) => e.stopPropagation()}
          >
            <h2 id="connect-server-title" className="text-base font-semibold text-slate-900">
              Connect a Real Server
            </h2>
            <p className="mt-1.5 text-xs leading-relaxed text-slate-600">
              Run the lightweight agent on your machine using the{" "}
              <code className="rounded bg-slate-100 px-1">AGENT_ENROLLMENT_KEY</code> from your{" "}
              <code className="rounded bg-slate-100 px-1">.env</code> file. It registers automatically and appears here within 5 seconds.
            </p>

            <div className="mt-4 space-y-3 text-xs">
              <div className="rounded-md border border-slate-200 bg-slate-50 p-3.5">
                <p className="font-semibold text-slate-800">Windows (PowerShell)</p>
                <pre className="mt-1.5 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-slate-700">
                  pip install -r monitoring-agents\windows-agent\requirements.txt{"\n"}
                  python monitoring-agents\windows-agent\agent.py --url http://127.0.0.1:8000 --enrollment-key YOUR_ENROLLMENT_KEY
                </pre>
              </div>

              <div className="rounded-md border border-slate-200 bg-slate-50 p-3.5">
                <p className="font-semibold text-slate-800">Ubuntu / Linux</p>
                <pre className="mt-1.5 overflow-x-auto whitespace-pre-wrap font-mono text-[11px] text-slate-700">
                  pip install -r monitoring-agents/ubuntu-agent/requirements.txt{"\n"}
                  python3 monitoring-agents/ubuntu-agent/agent.py --url http://HOST_IP:8000 --enrollment-key YOUR_ENROLLMENT_KEY
                </pre>
              </div>
            </div>

            <div className="mt-5 flex justify-end">
              <button
                type="button"
                onClick={() => setShowConnectModal(false)}
                className="rounded-md bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800"
              >
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  );
}
