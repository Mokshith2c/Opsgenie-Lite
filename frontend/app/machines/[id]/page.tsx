"use client";
import { useLiveRefresh } from "../../../components/LiveProvider";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceDot,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import ConfirmDialog from "../../../components/ConfirmDialog";
import ExpandableSection from "../../../components/ExpandableSection";
import FeedbackBanner from "../../../components/FeedbackBanner";
import { AlertTriangleIcon, ArrowRightIcon, CheckCircleIcon } from "../../../components/Icons";
import InfoTooltip from "../../../components/InfoTooltip";
import { useToast } from "../../../components/ToastProvider";
import {
  formatBytesPerSec,
  formatExactTimestamp,
  formatMetricValue,
  formatRelativeTime,
  humanizeIncidentStatus,
  humanizeMetric,
} from "../../../lib/humanize";
import {
  AlertItem,
  analyzeIncident,
  deleteMachine,
  ForecastResponse,
  getAlerts,
  getIncidents,
  getMachineAnomalies,
  getMachineBaseline,
  getMachineForecast,
  getMachineHealth,
  getMachineMetrics,
  getMachineResearch,
  Health,
  IncidentRecord,
  MetricPoint,
  ResearchResponse,
  resolveAlert,
} from "../../../services/api";

const STATUS_BADGE: Record<Health["status"], { label: string; style: string }> = {
  CRITICAL: { label: "Critical", style: "border-red-200 bg-red-50 text-red-800" },
  WARNING: { label: "Warning", style: "border-amber-200 bg-amber-50 text-amber-800" },
  OFFLINE: { label: "Offline", style: "border-slate-200 bg-slate-100 text-slate-700" },
  NO_DATA: { label: "Waiting for data", style: "border-slate-200 bg-slate-50 text-slate-600" },
  HEALTHY: { label: "Healthy", style: "border-emerald-200 bg-emerald-50 text-emerald-800" },
};

const TIMEFRAMES = [
  { minutes: 15, label: "15 min" },
  { minutes: 60, label: "1 hour" },
  { minutes: 360, label: "6 hours" },
  { minutes: 1440, label: "24 hours" },
];

type MetricKey = "cpu_percent" | "ram_percent" | "disk_percent";
const SERIES: { key: MetricKey; name: string; color: string }[] = [
  { key: "cpu_percent", name: "CPU", color: "#1d4ed8" },
  { key: "ram_percent", name: "Memory", color: "#0f766e" },
  { key: "disk_percent", name: "Disk", color: "#b45309" },
];

const fmtTime = (ts: number) =>
  new Date(ts).toLocaleTimeString([], { hour12: false, hour: "2-digit", minute: "2-digit", second: "2-digit" });

type ServerTab = "metrics" | "outlook" | "history";

export default function MachineDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { pushToast } = useToast();
  const id = params.id;

  const [tab, setTab] = useState<ServerTab>("metrics");
  const [minutes, setMinutes] = useState(60);
  // Which metric the chart focuses on; a single metric also shows its warning/critical lines
  const [focus, setFocus] = useState<MetricKey | "all">("all");
  const [hoverEvent, setHoverEvent] = useState<string | null>(null);
  const [flashAlertId, setFlashAlertId] = useState<string | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [metrics, setMetrics] = useState<MetricPoint[]>([]);
  const [baseline, setBaseline] = useState<Record<string, unknown> | null>(null);
  const [anomalies, setAnomalies] = useState<Record<string, unknown>[]>([]);
  const [forecast, setForecast] = useState<ForecastResponse | null>(null);
  const [research, setResearch] = useState<ResearchResponse | null>(null);
  const [activeAlerts, setActiveAlerts] = useState<AlertItem[]>([]);
  const [recentIncidents, setRecentIncidents] = useState<IncidentRecord[]>([]);
  const [investigating, setInvestigating] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [resolvingAlertId, setResolvingAlertId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [h, m, b, a, f, r, al, incs] = await Promise.all([
        getMachineHealth(id),
        getMachineMetrics(id, minutes),
        getMachineBaseline(id),
        getMachineAnomalies(id),
        getMachineForecast(id),
        getMachineResearch(id),
        getAlerts({ machine_id: id }),
        getIncidents(id),
      ]);
      setHealth(h);
      setMetrics(m.metrics);
      setBaseline(b);
      setAnomalies(a.anomalies);
      setForecast(f);
      setResearch(r);
      setActiveAlerts(al.alerts.filter((x) => x.status !== "RESOLVED"));
      setRecentIncidents(incs.incidents.slice(0, 6));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [id, minutes]);

  useLiveRefresh(load, ["metric", "alert", "incident"]);

  const handleInvestigate = async () => {
    setInvestigating(true);
    setError(null);
    try {
      const inc = await analyzeIncident(id);
      pushToast({
        tone: "success",
        title: "Investigation complete",
        message: `Report generated for ${inc.hostname}.`,
      });
      router.push(`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", title: "Investigation failed", message: msg });
      setInvestigating(false);
    }
  };

  const handleResolveAlert = async (alertId: string) => {
    setResolvingAlertId(alertId);
    try {
      await resolveAlert(alertId);
      pushToast({ tone: "success", message: "Alert marked as resolved." });
      await load();
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", message: msg });
    } finally {
      setResolvingAlertId(null);
    }
  };

  const handleDeleteMachine = async () => {
    setRemoving(true);
    try {
      await deleteMachine(id);
      pushToast({ tone: "info", message: `Removed ${health?.hostname ?? id} from monitoring.` });
      router.push("/");
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      setError(msg);
      pushToast({ tone: "error", message: msg });
      setRemoving(false);
      setConfirmRemove(false);
    }
  };

  const chartData = metrics.map((m) => ({
    ts: new Date(m.timestamp).getTime(),
    cpu_percent: m.cpu_percent,
    ram_percent: m.ram_percent,
    disk_percent: m.disk_percent,
  }))
    // a numeric time axis needs points in time order
    .sort((a, b) => a.ts - b.ts);
  const tStart = chartData.length ? chartData[0].ts : 0;
  const tEnd = chartData.length ? chartData[chartData.length - 1].ts : 0;
  const inWindow = (ts: number) => ts >= tStart && ts <= tEnd;
  const focusLimits = focus !== "all" ? health?.thresholds?.[focus] : undefined;

  // Alerts and unusual readings that happened inside the visible time window
  const chartEvents = [
    ...activeAlerts.map((al) => ({
      id: `alert-${al.alert_id}`,
      kind: "alert" as const,
      ts: new Date(al.created_at).getTime(),
      label: al.title,
      critical: al.severity === "CRITICAL",
      alertId: al.alert_id,
    })),
    ...anomalies
      .filter((a) => Boolean(a.is_anomaly) && typeof a.timestamp === "string")
      .map((a, i) => ({
        id: `anom-${i}-${a.timestamp as string}`,
        kind: "anomaly" as const,
        ts: new Date(a.timestamp as string).getTime(),
        label: "Unusual reading",
        critical: false,
        alertId: undefined as string | undefined,
      })),
  ]
    .filter((e) => inWindow(e.ts))
    .sort((a, b) => a.ts - b.ts);

  const valueAt = (ts: number, key: MetricKey) => {
    let best = chartData[0];
    for (const d of chartData) if (Math.abs(d.ts - ts) < Math.abs(best.ts - ts)) best = d;
    return best?.[key] ?? 0;
  };

  const jumpToAlert = (alertId: string) => {
    // Active alerts are listed on the History tab
    setTab("history");
    setTimeout(() => {
      document.getElementById(`alert-row-${alertId}`)?.scrollIntoView({
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth",
        block: "center",
      });
    }, 50);
    setFlashAlertId(alertId);
    setTimeout(() => setFlashAlertId(null), 2000);
  };

  const features =
    (baseline?.features as Record<string, { mean: number; std: number; p95: number; count: number }>) ?? {};
  const sampleCount = Number(baseline?.sample_count ?? 0);
  const minSamples = Number(baseline?.min_samples ?? 20);
  const baselineReady = Boolean(baseline?.baseline_ready);

  const latest = health?.latest;
  const needsAttention = health && health.status !== "HEALTHY" && health.status !== "NO_DATA";
  const badge = health ? STATUS_BADGE[health.status] : null;
  const canRemove = health && (health.data_source === "REAL" || health.status === "OFFLINE" || health.status === "NO_DATA");

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link href="/" className="text-xs font-medium text-blue-700 hover:underline">
            &larr; Back to Dashboard
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{health?.hostname ?? id}</h1>
            {badge && (
              <span className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${badge.style}`}>
                {badge.label}
              </span>
            )}
            {health && (
              <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-600">
                {health.data_source === "REAL" ? `Real server (${health.platform})` : "Simulated server"}
              </span>
            )}
          </div>
          {health && (
            <p className="mt-1 text-sm text-slate-600">
              {health.score !== null ? `Health score: ${health.score}/100 · ` : ""}
              Last updated {formatRelativeTime(health.last_seen)}
              {health.shares_resources_with ? ` · Shares physical host (${health.shares_resources_with})` : ""}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {canRemove && (
            <button
              type="button"
              onClick={() => setConfirmRemove(true)}
              className="rounded-md border border-red-200 bg-white px-3.5 py-2 text-sm font-medium text-red-700 hover:bg-red-50"
            >
              Remove Server
            </button>
          )}
          <button
            type="button"
            onClick={handleInvestigate}
            disabled={investigating || !health}
            className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            <span>{investigating ? "Investigating…" : needsAttention ? "Investigate Issue" : "Run AI Health Check"}</span>
            {!investigating && <ArrowRightIcon className="h-4 w-4" />}
          </button>
        </div>
      </div>

      {error && <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />}

      {/* Loading skeleton */}
      {!health && !error && (
        <div className="space-y-4">
          <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-24 animate-pulse rounded-lg border border-slate-200 bg-white" />
            ))}
          </div>
          <div className="h-72 animate-pulse rounded-lg border border-slate-200 bg-white" />
        </div>
      )}

      {health && (
        <>
          {/* Current Health Callout */}
          {health.status !== "NO_DATA" && (
            <div
              className={`flex items-start gap-2.5 rounded-lg border px-4 py-3.5 text-sm ${
                health.status === "CRITICAL"
                  ? "border-red-200 bg-red-50/70 text-red-900"
                  : health.status === "WARNING" || health.status === "OFFLINE"
                    ? "border-amber-200 bg-amber-50/70 text-amber-900"
                    : "border-emerald-200 bg-emerald-50/60 text-emerald-900"
              }`}
            >
              {health.status === "HEALTHY" ? (
                <CheckCircleIcon className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
              ) : (
                <AlertTriangleIcon className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
              )}
              <div>
                <p className="font-medium">
                  {health.status === "HEALTHY"
                    ? "This server is running within normal limits."
                    : "Current issues noticed on this server:"}
                </p>
                {health.status !== "HEALTHY" && health.reasons.length > 0 && (
                  <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs sm:text-sm">
                    {health.reasons.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}

          {/* Vitals Strip */}
          <section aria-label="Current server readings" className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-500">CPU Usage</p>
              <p className="mt-1.5 text-2xl font-semibold text-slate-900">
                {latest ? `${latest.cpu_percent.toFixed(1)}%` : "—"}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {health.thresholds?.cpu_percent ? `Warning at ${health.thresholds.cpu_percent.warn}%` : "\u00a0"}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-500">Memory Usage</p>
              <p className="mt-1.5 text-2xl font-semibold text-slate-900">
                {latest ? `${latest.ram_percent.toFixed(1)}%` : "—"}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {health.thresholds?.ram_percent ? `Warning at ${health.thresholds.ram_percent.warn}%` : "\u00a0"}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-500">Disk Space Used</p>
              <p className="mt-1.5 text-2xl font-semibold text-slate-900">
                {latest ? `${latest.disk_percent.toFixed(1)}%` : "—"}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {latest?.disk_io_errors ? (
                  <span className="font-medium text-red-700">{latest.disk_io_errors} disk errors detected</span>
                ) : (
                  "No disk errors"
                )}
              </p>
            </div>

            <div className="rounded-lg border border-slate-200 bg-white p-4">
              <p className="text-xs font-medium text-slate-500">Hardware &amp; Network</p>
              <p className="mt-1.5 text-lg font-semibold text-slate-900">
                {health.temperature === "Sensor unavailable" ? "Temp unavailable" : health.temperature}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                {latest?.fan_rpm != null ? `Fan: ${Math.round(latest.fan_rpm)} RPM` : "Fan sensor n/a"}
                {latest?.net_recv_per_sec != null ? ` · ↓ ${formatBytesPerSec(latest.net_recv_per_sec)}` : ""}
              </p>
            </div>
          </section>

          {/* Navigation Tabs */}
          <div className="overflow-x-auto border-b border-slate-200">
            <div role="tablist" aria-label="Server detail sections" className="flex min-w-max gap-1">
              {(
                [
                  { id: "metrics", label: "Usage & Running Programs" },
                  { id: "outlook", label: "Outlook & Baseline" },
                  {
                    id: "history",
                    label: "Alerts & Diagnoses",
                    count: activeAlerts.length + recentIncidents.length,
                  },
                ] as const
              ).map((t) => {
                const active = tab === t.id;
                return (
                  <button
                    key={t.id}
                    role="tab"
                    type="button"
                    aria-selected={active}
                    onClick={() => setTab(t.id)}
                    className={`inline-flex items-center gap-2 border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors ${
                      active
                        ? "border-slate-900 text-slate-900"
                        : "border-transparent text-slate-500 hover:border-slate-300 hover:text-slate-800"
                    }`}
                  >
                    <span>{t.label}</span>
                    {"count" in t && typeof t.count === "number" && (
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

          {/* Tab 1: Usage Chart & Top Programs */}
          {tab === "metrics" && (
            <div className="space-y-6">
              <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h2 className="text-base font-semibold text-slate-900">Resource Usage Over Time</h2>
                    <p className="text-xs text-slate-500">Live CPU, memory, and disk usage percentages.</p>
                  </div>
                  <div role="group" aria-label="Chart time range" className="flex rounded-md border border-slate-300 bg-slate-50 p-0.5 text-xs font-medium">
                    {TIMEFRAMES.map((tf) => (
                      <button
                        key={tf.minutes}
                        type="button"
                        aria-pressed={minutes === tf.minutes}
                        onClick={() => setMinutes(tf.minutes)}
                        className={`rounded px-2.5 py-1 transition-colors ${
                          minutes === tf.minutes ? "bg-white text-slate-900 shadow-sm" : "text-slate-600 hover:text-slate-900"
                        }`}
                      >
                        {tf.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap items-center gap-1.5 text-xs" role="group" aria-label="Chart focus">
                  <span className="mr-1 text-slate-500">Show:</span>
                  {[{ key: "all" as const, name: "All", color: "#475569" }, ...SERIES].map((sr) => (
                    <button
                      key={sr.key}
                      type="button"
                      aria-pressed={focus === sr.key}
                      onClick={() => setFocus(sr.key)}
                      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${
                        focus === sr.key ? "border-slate-800 bg-slate-800 text-white" : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"
                      }`}
                    >
                      <span aria-hidden className="h-2 w-2 rounded-full" style={{ background: sr.color }} />
                      {sr.name}
                    </button>
                  ))}
                  {focusLimits && (
                    <span className="ml-1 text-slate-500">
                      Dashed lines: warning {focusLimits.warn}%, critical {focusLimits.crit}%
                    </span>
                  )}
                </div>

                <div className="mt-2 h-72 w-full">
                  {chartData.length > 0 ? (
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={chartData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis
                          dataKey="ts"
                          type="number"
                          scale="time"
                          domain={["dataMin", "dataMax"]}
                          tickFormatter={fmtTime}
                          stroke="#94a3b8"
                          fontSize={11}
                        />
                        <YAxis domain={[0, 100]} stroke="#94a3b8" fontSize={11} unit="%" />
                        <Tooltip
                          labelFormatter={(v) => fmtTime(Number(v))}
                          formatter={(v: number, name: string) => [`${Number(v).toFixed(1)}%`, name]}
                        />
                        <Legend
                          onClick={(e) => {
                            const key = (e as { dataKey?: string }).dataKey as MetricKey | undefined;
                            if (key) setFocus((cur) => (cur === key ? "all" : key));
                          }}
                          wrapperStyle={{ cursor: "pointer" }}
                        />
                        {SERIES.filter((sr) => focus === "all" || focus === sr.key).map((sr) => (
                          <Line
                            key={sr.key}
                            type="monotone"
                            dataKey={sr.key}
                            name={sr.name}
                            stroke={sr.color}
                            dot={false}
                            isAnimationActive={false}
                            strokeWidth={focus === sr.key ? 2.5 : 2}
                          />
                        ))}
                        {focusLimits && (
                          <ReferenceLine y={focusLimits.warn} stroke="#d97706" strokeDasharray="6 4" ifOverflow="extendDomain" />
                        )}
                        {focusLimits && (
                          <ReferenceLine y={focusLimits.crit} stroke="#dc2626" strokeDasharray="6 4" ifOverflow="extendDomain" />
                        )}
                        {chartEvents
                          .filter((ev) => ev.kind === "alert")
                          .map((ev) => (
                            <ReferenceLine
                              key={ev.id}
                              x={ev.ts}
                              stroke={ev.critical ? "#dc2626" : "#d97706"}
                              strokeWidth={hoverEvent === ev.id ? 2.5 : 1}
                              strokeOpacity={hoverEvent && hoverEvent !== ev.id ? 0.35 : 0.9}
                            />
                          ))}
                        {chartEvents
                          .filter((ev) => ev.kind === "anomaly")
                          .map((ev) => (
                            <ReferenceDot
                              key={ev.id}
                              x={ev.ts}
                              y={valueAt(ev.ts, focus === "all" ? "cpu_percent" : focus)}
                              r={hoverEvent === ev.id ? 6 : 4}
                              fill="#7c3aed"
                              stroke="#fff"
                            />
                          ))}
                      </LineChart>
                    </ResponsiveContainer>
                  ) : (
                    <div className="flex h-full items-center justify-center text-sm text-slate-500">
                      Waiting for metric readings from this server…
                    </div>
                  )}
                </div>

                {chartEvents.length > 0 && (
                  <div className="mt-3 border-t border-slate-100 pt-3">
                    <p className="text-xs font-medium text-slate-600">In this window</p>
                    <ul className="mt-1.5 flex flex-wrap gap-1.5">
                      {chartEvents.slice(-12).map((ev) => (
                        <li key={ev.id}>
                          <button
                            type="button"
                            onMouseEnter={() => setHoverEvent(ev.id)}
                            onMouseLeave={() => setHoverEvent(null)}
                            onFocus={() => setHoverEvent(ev.id)}
                            onBlur={() => setHoverEvent(null)}
                            onClick={() => ev.alertId && jumpToAlert(ev.alertId)}
                            disabled={!ev.alertId}
                            title={ev.alertId ? "Show this alert" : undefined}
                            className={`inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] ${
                              ev.kind === "anomaly"
                                ? "border-violet-200 bg-violet-50 text-violet-800"
                                : ev.critical
                                  ? "border-red-200 bg-red-50 text-red-800 hover:bg-red-100"
                                  : "border-amber-200 bg-amber-50 text-amber-800 hover:bg-amber-100"
                            }`}
                          >
                            <span className="tabular-nums">{fmtTime(ev.ts)}</span>
                            <span className="max-w-[14rem] truncate">{ev.label}</span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </section>

              <div className="grid gap-6 lg:grid-cols-2">
                <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                  <h2 className="text-base font-semibold text-slate-900">Top Running Programs</h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Programs using the most processor power (sensitive arguments are scrubbed locally).
                  </p>

                  {latest?.top_cpu_processes && latest.top_cpu_processes.length > 0 ? (
                    <div className="mt-4 divide-y divide-slate-100 rounded-md border border-slate-200">
                      {latest.top_cpu_processes.slice(0, 5).map((p) => (
                        <div key={p.pid} className="flex items-center justify-between px-3.5 py-2.5 text-xs">
                          <span className="font-medium text-slate-800">{p.name}</span>
                          <span className="text-slate-600">
                            CPU {p.cpu_percent.toFixed(1)}% · Memory {p.memory_percent.toFixed(1)}%
                          </span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="mt-4 text-xs text-slate-500">No active program breakdown available yet.</p>
                  )}
                </section>

                <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                  <h2 className="text-base font-semibold text-slate-900">Recent Behavior Checks</h2>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Latest automated checks for unusual spikes or combined metric changes.
                  </p>

                  {anomalies.length > 0 ? (
                    <div className="mt-4 divide-y divide-slate-100 rounded-md border border-slate-200">
                      {anomalies.slice(0, 5).map((a, idx) => {
                        const isAnom = Boolean(a.is_anomaly);
                        const reasons = Array.isArray(a.reasons) ? (a.reasons as string[]) : [];
                        return (
                          <div key={idx} className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs">
                            <div className="min-w-0">
                              <span className={`font-medium ${isAnom ? "text-red-700" : "text-emerald-700"}`}>
                                {isAnom ? "Unusual activity" : "Normal reading"}
                              </span>
                              {reasons.length > 0 && (
                                <p className="truncate text-slate-500">{reasons[0]}</p>
                              )}
                            </div>
                            <span className="shrink-0 text-slate-500">
                              {a.timestamp ? formatRelativeTime(String(a.timestamp)) : ""}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="mt-4 text-xs text-slate-500">No behavior checks recorded yet.</p>
                  )}
                </section>
              </div>
            </div>
          )}

          {/* Tab 2: Outlook & Normal Baseline */}
          {tab === "outlook" && (
            <div className="space-y-6">
              <div className="grid gap-6 lg:grid-cols-2">
                <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                  <div className="flex items-center gap-1.5">
                    <h2 className="text-base font-semibold text-slate-900">15-Minute Outlook</h2>
                    <InfoTooltip
                      label="15-Minute Outlook"
                      explanation="Uses recent trend slope and weighted moving averages to estimate whether resource usage is heading toward warning limits."
                    />
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Estimates where usage is heading based on recent trends.
                  </p>

                  {forecast?.ready ? (
                    <div className="mt-4 space-y-3">
                      <div
                        className={`rounded-md border px-3.5 py-2.5 text-xs ${
                          forecast.highest_breach_risk >= 0.5
                            ? "border-amber-200 bg-amber-50 text-amber-900"
                            : "border-slate-200 bg-slate-50 text-slate-700"
                        }`}
                      >
                        {forecast.highest_breach_risk >= 0.5 ? (
                          <span>
                            <strong>Heads up:</strong> {(forecast.highest_breach_risk * 100).toFixed(0)}% chance of exceeding safe limits in the next 15 minutes.
                          </span>
                        ) : (
                          <span>
                            Usage is projected to stay within safe limits over the next 15 minutes (
                            {(forecast.highest_breach_risk * 100).toFixed(0)}% risk).
                          </span>
                        )}
                      </div>

                      <div className="divide-y divide-slate-100 rounded-md border border-slate-200">
                        {Object.entries(forecast.forecasts).map(([metricKey, f]) => {
                          const h15 = f.horizons[1] ?? f.horizons[0];
                          const mLabel = humanizeMetric(metricKey).label;
                          const riskPct = Math.round(h15.warning_breach_prob * 100);
                          return (
                            <div key={metricKey} className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-xs">
                              <div>
                                <p className="font-medium text-slate-800">{mLabel}</p>
                                <p className="text-slate-500">
                                  Now {f.current}% &rarr; Expected {h15.predicted}% (range {h15.lower_90}–{h15.upper_90}%)
                                </p>
                              </div>
                              <span
                                className={`shrink-0 rounded px-2 py-0.5 font-medium ${
                                  riskPct >= 50
                                    ? "bg-amber-100 text-amber-800"
                                    : "bg-slate-100 text-slate-600"
                                }`}
                              >
                                {riskPct}% risk
                              </span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ) : (
                    <p className="mt-4 rounded-md bg-slate-50 p-3.5 text-xs text-slate-600">
                      {forecast?.reason ?? "Collecting enough readings to estimate short-term trends…"}
                    </p>
                  )}
                </section>

                <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                  <div className="flex items-center gap-1.5">
                    <h2 className="text-base font-semibold text-slate-900">Normal Behavior &amp; Sudden Changes</h2>
                    <InfoTooltip
                      label="Normal Baseline"
                      explanation="Learns each server's typical CPU, memory, and network range so unusual shifts are flagged automatically."
                    />
                  </div>
                  <p className="mt-0.5 text-xs text-slate-500">
                    Compares recent readings against what is normal for this specific server.
                  </p>

                  <div className="mt-4 space-y-3 text-xs">
                    <div className="rounded-md border border-slate-200 bg-slate-50 p-3.5">
                      <p className="font-medium text-slate-800">
                        {baselineReady
                          ? `Normal baseline learned (${sampleCount} readings analyzed)`
                          : `Still learning normal behavior (${sampleCount} of ${minSamples} readings)`}
                      </p>
                      <p className="mt-1 text-slate-600">
                        {baselineReady
                          ? "Automatic unusual-activity checks are active for this server."
                          : `Once ${minSamples} readings are collected, automatic unusual-activity detection turns on.`}
                      </p>
                    </div>

                    {research && (
                      <>
                        <div className="rounded-md border border-slate-200 bg-white p-3.5">
                          <p className="font-medium text-slate-800">
                            Workload stability:{" "}
                            <span className={research.drift.drift_detected ? "text-amber-700" : "text-emerald-700"}>
                              {research.drift.drift_detected ? "Shifted recently" : "Steady"}
                            </span>
                          </p>
                          <p className="mt-1 text-slate-600">
                            {research.drift.drift_detected
                              ? "Average usage has noticeably changed compared to earlier readings."
                              : research.drift.ready
                                ? "Current usage matches earlier baseline patterns."
                                : "Collecting more history to check long-term workload shifts."}
                          </p>
                        </div>

                        {research.change_points.length > 0 && (
                          <div>
                            <p className="mb-1.5 font-medium text-slate-700">Sudden shifts detected:</p>
                            <ul className="space-y-1.5">
                              {research.change_points.map((cp, i) => (
                                <li key={i} className="flex items-center justify-between rounded-md border border-amber-200 bg-amber-50/70 px-3 py-2 text-amber-900">
                                  <span>
                                    <strong>{humanizeMetric(cp.metric).label}</strong> jumped from {cp.before_mean}% to {cp.after_mean}%
                                  </span>
                                  {cp.timestamp && (
                                    <span className="text-[11px] text-amber-700">
                                      {new Date(cp.timestamp).toLocaleTimeString([], { hour12: false })}
                                    </span>
                                  )}
                                </li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </section>
              </div>

              <ExpandableSection
                title="Technical Baseline Statistics"
                subtitle={`Per-machine rolling baseline statistics (${sampleCount} samples collected; minimum ${minSamples})`}
              >
                {Object.keys(features).length === 0 ? (
                  <p className="text-xs text-slate-500">No baseline feature statistics available yet.</p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead className="border-b border-slate-200 text-slate-600">
                        <tr>
                          <th className="py-2 pr-4 font-medium">Metric</th>
                          <th className="py-2 pr-4 font-medium">Average (Mean)</th>
                          <th className="py-2 pr-4 font-medium">Spread (Std Dev)</th>
                          <th className="py-2 font-medium">95th Percentile (p95)</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(features).map(([k, v]) => (
                          <tr key={k} className="border-b border-slate-100">
                            <td className="py-2 pr-4 font-medium text-slate-800">{humanizeMetric(k).label}</td>
                            <td className="py-2 pr-4">{formatMetricValue(k, v.mean)}</td>
                            <td className="py-2 pr-4">{v.std.toFixed(2)}</td>
                            <td className="py-2">{formatMetricValue(k, v.p95)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </ExpandableSection>
            </div>
          )}

          {/* Tab 3: Alerts & Diagnoses */}
          {tab === "history" && (
            <div className="grid gap-6 lg:grid-cols-2">
              <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-slate-900">Active Alerts ({activeAlerts.length})</h2>
                  <Link href="/alerts" className="text-xs font-medium text-blue-700 hover:underline">
                    All alerts &rarr;
                  </Link>
                </div>
                {activeAlerts.length === 0 ? (
                  <div className="mt-4 rounded-md border border-dashed border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
                    No active alerts for this server.
                  </div>
                ) : (
                  <div className="mt-4 divide-y divide-slate-100 rounded-md border border-slate-200">
                    {activeAlerts.map((al) => (
                      <div
                        key={al.alert_id}
                        id={`alert-row-${al.alert_id}`}
                        className={`flex items-center justify-between gap-3 px-3.5 py-3 text-xs transition-colors duration-500 motion-reduce:transition-none ${
                          flashAlertId === al.alert_id ? "bg-amber-50" : ""
                        }`}
                      >
                        <div className="min-w-0">
                          <p className="truncate font-medium text-slate-900">{al.title}</p>
                          <p className="mt-0.5 text-slate-500">
                            {al.severity === "CRITICAL" ? "Critical" : "Warning"} · Repeated {al.occurrence_count}x
                          </p>
                        </div>
                        <button
                          type="button"
                          disabled={resolvingAlertId === al.alert_id}
                          onClick={() => handleResolveAlert(al.alert_id)}
                          className="shrink-0 rounded border border-emerald-300 bg-white px-3 py-1 font-medium text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
                        >
                          {resolvingAlertId === al.alert_id ? "Saving…" : "Resolve"}
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              <section className="rounded-lg border border-slate-200 bg-white p-5 sm:p-6">
                <div className="flex items-center justify-between gap-2">
                  <h2 className="text-base font-semibold text-slate-900">Recent AI Investigations</h2>
                  <Link href="/incidents" className="text-xs font-medium text-blue-700 hover:underline">
                    All incidents &rarr;
                  </Link>
                </div>
                {recentIncidents.length === 0 ? (
                  <div className="mt-4 rounded-md border border-dashed border-slate-200 bg-slate-50 p-6 text-center text-xs text-slate-500">
                    No investigations have been run for this server yet.
                  </div>
                ) : (
                  <div className="mt-4 divide-y divide-slate-100 rounded-md border border-slate-200">
                    {recentIncidents.map((inc) => {
                      const st = humanizeIncidentStatus(inc.status);
                      return (
                        <Link
                          key={inc.incident_id}
                          href={`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`}
                          className="flex items-center justify-between gap-3 px-3.5 py-3 text-xs hover:bg-slate-50"
                        >
                          <div className="min-w-0">
                            <p className="truncate font-medium text-slate-900">{inc.primary_cause}</p>
                            <p className="mt-0.5 text-slate-500" title={formatExactTimestamp(inc.created_at)}>
                              {st.label} · {formatRelativeTime(inc.created_at)}
                            </p>
                          </div>
                          <ArrowRightIcon className="h-3.5 w-3.5 shrink-0 text-slate-400" />
                        </Link>
                      );
                    })}
                  </div>
                )}
              </section>
            </div>
          )}
        </>
      )}

      <ConfirmDialog
        open={confirmRemove}
        title={`Remove "${health?.hostname ?? id}"?`}
        description="This removes the server and its stored metrics and alerts from the dashboard. If a real monitoring agent is still running on it, it can re-register later."
        confirmLabel="Remove Server"
        tone="danger"
        busy={removing}
        onConfirm={handleDeleteMachine}
        onCancel={() => setConfirmRemove(false)}
      />
    </main>
  );
}
