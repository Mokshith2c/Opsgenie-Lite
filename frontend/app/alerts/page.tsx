"use client";
import { useLiveRefresh } from "../../components/LiveProvider";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useMemo, useRef, useState } from "react";
import { useKeyboardShortcut } from "../../lib/useKeyboardShortcut";
import { useUrlState } from "../../lib/useUrlState";
import ConfirmDialog from "../../components/ConfirmDialog";
import ExpandableSection from "../../components/ExpandableSection";
import FeedbackBanner from "../../components/FeedbackBanner";
import { ArrowRightIcon, CheckCircleIcon, SearchIcon } from "../../components/Icons";
import InfoTooltip from "../../components/InfoTooltip";
import { useToast } from "../../components/ToastProvider";
import {
  formatExactTimestamp,
  formatRelativeTime,
  humanizeAlertSource,
  humanizeSeverity,
} from "../../lib/humanize";
import {
  acknowledgeAlert,
  AlertCluster,
  AlertItem,
  analyzeIncident,
  getAlerts,
  getGroupedAlerts,
  getMachines,
  reopenAlert,
  GroupedAlerts,
  Health,
  resolveAlert,
  resolveAllAlerts,
} from "../../services/api";

const STATUS_LABEL: Record<AlertItem["status"], { label: string; style: string }> = {
  OPEN: { label: "Open", style: "border-red-200 bg-red-50 text-red-800" },
  ACKNOWLEDGED: { label: "Seen", style: "border-amber-200 bg-amber-50 text-amber-800" },
  RESOLVED: { label: "Resolved", style: "border-emerald-200 bg-emerald-50 text-emerald-800" },
};

function describeClusterKind(kind: string): { title: string; subtitle: string } {
  switch (kind) {
    case "rack_thermal":
      return {
        title: "Shared Rack Cooling Issue",
        subtitle: "Multiple servers in the same rack are overheating together.",
      };
    case "dependency_chain":
      return {
        title: "Connected Service Slowdown",
        subtitle: "One busy service is affecting the servers that depend on it.",
      };
    case "single_machine":
      return {
        title: "Single Server Issue",
        subtitle: "Alerts isolated to one server.",
      };
    default:
      return {
        title: "Related Alerts",
        subtitle: "Grouped because they happened together.",
      };
  }
}

export default function AlertsPage() {
  const router = useRouter();
  const { pushToast } = useToast();
  const [alerts, setAlerts] = useState<AlertItem[] | null>(null);
  const [machines, setMachines] = useState<Health[]>([]);
  const [grouped, setGrouped] = useState<GroupedAlerts | null>(null);
  // Filters live in the URL so a filtered view can be reloaded or shared
  const [tab, setTab] = useUrlState<"ACTIVE" | "RESOLVED" | "ALL">("tab", "ACTIVE");
  const [severityFilter, setSeverityFilter] = useUrlState<string>("severity", "");
  const [sourceFilter, setSourceFilter] = useUrlState<string>("source", "");
  const [query, setQuery] = useUrlState<string>("q", "");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const searchRef = useRef<HTMLInputElement>(null);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [confirmResolveAll, setConfirmResolveAll] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getAlerts({ data_source: sourceFilter || undefined })
      .then((d) => {
        setAlerts(d.alerts);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    getGroupedAlerts().then(setGrouped).catch(() => setGrouped(null));
    getMachines().then(setMachines).catch(() => {});
  }, [sourceFilter]);

  useLiveRefresh(load, ["alert"]);

  const machineIdByHostname = useMemo(() => {
    const map = new Map<string, string>();
    machines.forEach((m) => map.set(m.hostname, m.machine_id));
    (alerts ?? []).forEach((a) => map.set(a.hostname, a.machine_id));
    return map;
  }, [machines, alerts]);

  const handleAck = async (al: AlertItem) => {
    setBusyKey(`ack-${al.alert_id}`);
    try {
      await acknowledgeAlert(al.alert_id);
      pushToast({ tone: "success", message: `Marked "${al.title}" on ${al.hostname} as seen.` });
      load();
    } catch (e) {
      pushToast({ tone: "error", title: "Action failed", message: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusyKey(null);
    }
  };

  const handleResolve = async (al: AlertItem) => {
    setBusyKey(`res-${al.alert_id}`);
    try {
      await resolveAlert(al.alert_id);
      const previous = al.status === "ACKNOWLEDGED" ? "ACKNOWLEDGED" : "OPEN";
      pushToast({
        tone: "success",
        message: `Resolved "${al.title}" on ${al.hostname}.`,
        durationMs: 8000,
        action: {
          label: "Undo",
          onClick: () => {
            reopenAlert(al.alert_id, previous)
              .then(load)
              .catch((e) => pushToast({ tone: "error", message: e instanceof Error ? e.message : String(e) }));
          },
        },
      });
      load();
    } catch (e) {
      pushToast({ tone: "error", title: "Resolve failed", message: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusyKey(null);
    }
  };

  const runBulk = async (kind: "ack" | "resolve") => {
    const targets = (alerts ?? []).filter((a) => selected.has(a.alert_id) && a.status !== "RESOLVED");
    if (targets.length === 0) return;
    setBusyKey(`bulk-${kind}`);
    const results = await Promise.allSettled(
      targets.map((a) => (kind === "ack" ? acknowledgeAlert(a.alert_id) : resolveAlert(a.alert_id)))
    );
    const ok = targets.filter((_, i) => results[i].status === "fulfilled");
    const failed = targets.length - ok.length;
    setSelected(new Set());
    setBusyKey(null);
    load();
    const verb = kind === "ack" ? "Marked" : "Resolved";
    const what = `${ok.length} alert${ok.length === 1 ? "" : "s"}`;
    pushToast({
      tone: failed ? "warning" : "success",
      message: `${verb} ${what}${kind === "ack" ? " as seen" : ""}.${failed ? ` ${failed} could not be updated.` : ""}`,
      durationMs: kind === "resolve" ? 8000 : 5000,
      action:
        kind === "resolve" && ok.length > 0
          ? {
              label: "Undo",
              onClick: () => {
                Promise.allSettled(
                  ok.map((a) => reopenAlert(a.alert_id, a.status === "ACKNOWLEDGED" ? "ACKNOWLEDGED" : "OPEN"))
                ).then(load);
              },
            }
          : undefined,
    });
  };

  const toggleSelected = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  useKeyboardShortcut("/", (e) => {
    e.preventDefault();
    searchRef.current?.focus();
  });
  useKeyboardShortcut("Escape", () => setSelected(new Set()));

  const handleResolveAll = async () => {
    setBusyKey("resolve-all");
    try {
      const res = await resolveAllAlerts({ data_source: sourceFilter || undefined });
      pushToast({
        tone: "success",
        title: "Alerts resolved",
        message: `Marked ${res.resolved_count} active alert${res.resolved_count === 1 ? "" : "s"} as resolved.`,
      });
      setConfirmResolveAll(false);
      load();
    } catch (e) {
      pushToast({ tone: "error", title: "Bulk resolve failed", message: e instanceof Error ? e.message : String(e) });
    } finally {
      setBusyKey(null);
    }
  };

  const handleInvestigate = async (machineId: string, alertId?: string, key?: string) => {
    setBusyKey(key ?? `inv-${machineId}`);
    try {
      const inc = await analyzeIncident(machineId, alertId);
      pushToast({
        tone: "success",
        title: "AI investigation complete",
        message: `Structured report ready for ${inc.hostname}.`,
      });
      router.push(`/incidents?highlight=${encodeURIComponent(inc.incident_id)}`);
    } catch (e) {
      pushToast({
        tone: "error",
        title: "Investigation failed",
        message: e instanceof Error ? e.message : String(e),
      });
      setBusyKey(null);
    }
  };

  const handleInvestigateCluster = (c: AlertCluster) => {
    const targetHost =
      c.probable_origin && machineIdByHostname.has(c.probable_origin)
        ? c.probable_origin
        : c.machines[0];
    const machineId = targetHost ? machineIdByHostname.get(targetHost) : undefined;
    if (!machineId) return;
    handleInvestigate(machineId, undefined, `cluster-${c.cluster_id}`);
  };

  const list = alerts ?? [];
  const activeCount = list.filter((a) => a.status !== "RESOLVED").length;
  const resolvedCount = list.filter((a) => a.status === "RESOLVED").length;

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return list.filter((a) => {
      if (tab === "ACTIVE" && a.status === "RESOLVED") return false;
      if (tab === "RESOLVED" && a.status !== "RESOLVED") return false;
      if (severityFilter && a.severity !== severityFilter) return false;
      if (q) {
        const hay = `${a.hostname} ${a.title} ${a.description} ${a.reasons.join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [list, tab, severityFilter, query]);

  const selectable = filtered.filter((a) => a.status !== "RESOLVED");
  const selectedVisible = selectable.filter((a) => selected.has(a.alert_id));
  const allSelected = selectable.length > 0 && selectedVisible.length === selectable.length;

  return (
    <main className="mx-auto max-w-6xl space-y-6 p-4 sm:p-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-slate-900">Alerts</h1>
          <p className="prose-measure mt-1 text-sm text-slate-600">
            Problems detected across your servers. Related alerts are grouped automatically so you can investigate the likely origin first.
          </p>
        </div>
        {activeCount > 0 && (
          <button
            type="button"
            onClick={() => setConfirmResolveAll(true)}
            className="rounded-md border border-slate-300 bg-white px-3.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            Resolve all active ({activeCount})
          </button>
        )}
      </div>

      {error && (
        <FeedbackBanner tone="error" message={error} onDismiss={() => setError(null)} />
      )}

      {/* Related Alert Groups (Collapsible Noise Reduction) */}
      {grouped && grouped.raw_alert_count > 0 && (
        <ExpandableSection
          defaultOpen
          title={`Likely Root Issues (${grouped.cluster_count})`}
          subtitle={`${grouped.raw_alert_count} active alert${
            grouped.raw_alert_count === 1 ? "" : "s"
          } grouped into ${grouped.cluster_count} probable cause${grouped.cluster_count === 1 ? "" : "s"}`}
          badge={
            grouped.noise_reduction_pct > 0 ? (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-medium text-emerald-800">
                <span>{grouped.noise_reduction_pct}% less alert noise</span>
                <InfoTooltip
                  label="Alert Grouping"
                  explanation="Combines alerts from the same rack cooling issue or dependency cascade so you can investigate the source instead of each symptom."
                />
              </span>
            ) : undefined
          }
        >
          <div className="grid gap-3 md:grid-cols-2">
            {grouped.clusters.map((c) => {
              const desc = describeClusterKind(c.kind);
              const sev = humanizeSeverity(c.severity);
              const targetHost =
                c.probable_origin && machineIdByHostname.has(c.probable_origin)
                  ? c.probable_origin
                  : c.machines[0];
              const canDiagnose = Boolean(targetHost && machineIdByHostname.get(targetHost));

              return (
                <div
                  key={c.cluster_id}
                  className="flex flex-col justify-between gap-3 rounded-lg border border-slate-200 bg-slate-50/70 p-4 text-xs"
                >
                  <div>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-slate-900">{desc.title}</span>
                      <span className={`rounded-full border px-2 py-0.5 font-medium ${sev.pill}`}>
                        {sev.label}
                      </span>
                    </div>
                    <p className="mt-1 leading-relaxed text-slate-600">{desc.subtitle}</p>
                    <p className="mt-2.5 text-slate-700">
                      <span className="font-medium">Affected servers:</span> {c.machines.join(", ")} ({c.alert_count} alert
                      {c.alert_count === 1 ? "" : "s"})
                    </p>
                    {c.probable_origin && (
                      <p className="mt-1 text-blue-800">
                        <span className="font-medium">Likely origin:</span> {c.probable_origin}
                      </p>
                    )}
                  </div>

                  {canDiagnose && (
                    <div className="flex justify-end">
                      <button
                        type="button"
                        onClick={() => handleInvestigateCluster(c)}
                        disabled={busyKey === `cluster-${c.cluster_id}`}
                        className="inline-flex items-center gap-1.5 rounded-md bg-slate-900 px-3.5 py-1.5 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                      >
                        <span>
                          {busyKey === `cluster-${c.cluster_id}`
                            ? "Investigating…"
                            : `Investigate ${targetHost}`}
                        </span>
                        <ArrowRightIcon className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </ExpandableSection>
      )}

      {/* Tabs, Search & Filters */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Alert status" className="flex rounded-md border border-slate-300 bg-white p-0.5 text-xs font-medium">
          {(
            [
              ["ACTIVE", `Active (${activeCount})`],
              ["RESOLVED", `Resolved (${resolvedCount})`],
              ["ALL", `All (${list.length})`],
            ] as const
          ).map(([val, label]) => (
            <button
              key={val}
              role="tab"
              type="button"
              aria-selected={tab === val}
              onClick={() => setTab(val)}
              className={`rounded px-3 py-1.5 transition-colors ${
                tab === val ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
              }`}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="relative min-w-[200px]">
            <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              ref={searchRef}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search  ( / )"
              aria-label="Search alerts"
              className="w-full rounded-md border border-slate-300 bg-white py-1.5 pl-9 pr-3 text-xs text-slate-900 placeholder:text-slate-400"
            />
          </div>
          <select
            aria-label="Filter by severity"
            value={severityFilter}
            onChange={(e) => setSeverityFilter(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-800"
          >
            <option value="">All severities</option>
            <option value="CRITICAL">Critical</option>
            <option value="WARNING">Warning</option>
            <option value="INFO">Info</option>
          </select>
          <select
            aria-label="Filter by server source"
            value={sourceFilter}
            onChange={(e) => setSourceFilter(e.target.value)}
            className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-800"
          >
            <option value="">All sources</option>
            <option value="REAL">Real servers</option>
            <option value="SIMULATED">Simulated servers</option>
          </select>
        </div>
      </div>

      {/* Loading skeleton */}
      {!alerts && !error && (
        <div className="space-y-3">
          {[1, 2, 3].map((i) => (
            <div key={i} className="h-28 animate-pulse rounded-lg border border-slate-200 bg-white p-5" />
          ))}
        </div>
      )}

      {/* Bulk actions */}
      {selectable.length > 0 && (
        <div className="sticky top-0 z-10 flex flex-wrap items-center gap-3 rounded-md border border-slate-200 bg-white/95 px-4 py-2.5 text-xs backdrop-blur">
          <label className="inline-flex items-center gap-2 font-medium text-slate-700">
            <input
              type="checkbox"
              checked={allSelected}
              onChange={() =>
                setSelected(allSelected ? new Set() : new Set(selectable.map((a) => a.alert_id)))
              }
              className="h-4 w-4 rounded border-slate-300"
            />
            {selectedVisible.length > 0 ? `${selectedVisible.length} selected` : "Select all"}
          </label>
          {selectedVisible.length > 0 && (
            <>
              <button
                type="button"
                onClick={() => runBulk("ack")}
                disabled={busyKey !== null}
                className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {busyKey === "bulk-ack" ? "Saving…" : "Mark seen"}
              </button>
              <button
                type="button"
                onClick={() => runBulk("resolve")}
                disabled={busyKey !== null}
                className="rounded-md border border-emerald-300 bg-white px-3 py-1.5 font-medium text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
              >
                {busyKey === "bulk-resolve" ? "Saving…" : "Mark resolved"}
              </button>
              <button
                type="button"
                onClick={() => setSelected(new Set())}
                className="text-slate-500 hover:text-slate-800"
              >
                Clear (Esc)
              </button>
            </>
          )}
        </div>
      )}

      {/* Alert Cards */}
      {alerts && filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-slate-300 bg-white p-8 text-center">
          <CheckCircleIcon className="h-7 w-7 text-emerald-600" />
          <p className="mt-2.5 text-sm font-semibold text-slate-800">
            {tab === "ACTIVE" && !query && !severityFilter
              ? "No active alerts right now."
              : "No alerts match your current filters."}
          </p>
          <p className="mt-1 max-w-md text-xs leading-relaxed text-slate-500">
            {tab === "ACTIVE" && !query && !severityFilter
              ? "All monitored servers are currently within normal thresholds. You can run a practice scenario in Monitoring & Lab to test detection."
              : "Try clearing your search or changing the status and severity filters."}
          </p>
          {(query || severityFilter || sourceFilter) && (
            <button
              type="button"
              onClick={() => {
                setQuery("");
                setSeverityFilter("");
                setSourceFilter("");
              }}
              className="mt-3 rounded-md border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              Clear filters
            </button>
          )}
        </div>
      ) : (
        <div className="space-y-3.5">
          {filtered.map((a) => {
            const sev = humanizeSeverity(a.severity);
            const st = STATUS_LABEL[a.status];
            return (
              <article
                key={a.alert_id}
                className={`rounded-lg border bg-white p-5 ${
                  selected.has(a.alert_id) ? "border-blue-400 ring-1 ring-blue-200" : "border-slate-200"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-4">
                  {a.status !== "RESOLVED" && (
                    <input
                      type="checkbox"
                      aria-label={`Select alert ${a.title} on ${a.hostname}`}
                      checked={selected.has(a.alert_id)}
                      onChange={() => toggleSelected(a.alert_id)}
                      className="mt-1 h-4 w-4 shrink-0 rounded border-slate-300"
                    />
                  )}
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-medium ${sev.pill}`}>
                        <span aria-hidden className={`h-1.5 w-1.5 rounded-full ${sev.dot}`} />
                        {sev.label}
                      </span>
                      <span className={`rounded-full border px-2.5 py-0.5 font-medium ${st.style}`}>
                        {st.label}
                      </span>
                      <Link
                        href={`/machines/${a.machine_id}`}
                        className="font-semibold text-blue-700 hover:underline"
                      >
                        {a.hostname}
                      </Link>
                      <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-600">
                        {a.data_source === "REAL" ? "Real" : "Simulated"}
                      </span>
                      <span
                        className="text-slate-500"
                        title={formatExactTimestamp(a.updated_at)}
                      >
                        {humanizeAlertSource(a.source)} · Repeated {a.occurrence_count}x · Updated{" "}
                        {formatRelativeTime(a.updated_at)}
                      </span>
                    </div>

                    <h3 className="mt-2.5 text-base font-semibold text-slate-900">{a.title}</h3>
                    <p className="prose-measure mt-1 text-sm leading-relaxed text-slate-600">
                      {a.description}
                    </p>

                    {a.reasons.length > 0 && (
                      <ul className="prose-measure mt-2.5 list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-600">
                        {a.reasons.map((r, i) => (
                          <li key={i}>{r}</li>
                        ))}
                      </ul>
                    )}
                  </div>

                  <div className="flex shrink-0 flex-wrap items-center gap-2 text-xs">
                    {a.status === "OPEN" && (
                      <button
                        type="button"
                        onClick={() => handleAck(a)}
                        disabled={busyKey === `ack-${a.alert_id}`}
                        className="rounded-md border border-slate-300 bg-white px-3 py-1.5 font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                      >
                        {busyKey === `ack-${a.alert_id}` ? "Saving…" : "Mark seen"}
                      </button>
                    )}
                    {a.status !== "RESOLVED" && (
                      <button
                        type="button"
                        onClick={() => handleResolve(a)}
                        disabled={busyKey === `res-${a.alert_id}`}
                        className="rounded-md border border-emerald-300 bg-white px-3 py-1.5 font-medium text-emerald-800 hover:bg-emerald-50 disabled:opacity-50"
                      >
                        {busyKey === `res-${a.alert_id}` ? "Saving…" : "Mark resolved"}
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => handleInvestigate(a.machine_id, a.alert_id, `inv-${a.alert_id}`)}
                      disabled={busyKey === `inv-${a.alert_id}`}
                      className="inline-flex items-center gap-1 rounded-md bg-slate-900 px-3.5 py-1.5 font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                    >
                      <span>{busyKey === `inv-${a.alert_id}` ? "Investigating…" : "Investigate"}</span>
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      <ConfirmDialog
        open={confirmResolveAll}
        title="Resolve all active alerts?"
        description={`This will mark ${activeCount} open or seen alert${activeCount === 1 ? "" : "s"} as resolved. If a server problem is still happening, new readings will re-open the alert automatically.`}
        confirmLabel="Resolve All"
        busy={busyKey === "resolve-all"}
        onConfirm={handleResolveAll}
        onCancel={() => setConfirmResolveAll(false)}
      />
    </main>
  );
}
