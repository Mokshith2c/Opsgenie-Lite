// Plain-language labels and formatters so non-technical operators can understand every screen naturally.

export const FAULT_INFO: Record<string, { label: string; summary: string }> = {
  cooling_failure: {
    label: "Rack cooling failure",
    summary: "All servers in the same rack overheat while cooling fans spin at maximum speed.",
  },
  cascading_db_slowdown: {
    label: "Database slowdown",
    summary: "The database stalls and causes heavy load across dependent web, API, and worker servers.",
  },
  fan_failure: {
    label: "Server fan failure",
    summary: "One server's cooling fan stops spinning, causing only that server to overheat.",
  },
  disk_failing: {
    label: "Failing disk drive",
    summary: "Rising disk read/write errors and sluggish I/O performance on a single server.",
  },
  cpu_saturation: {
    label: "High CPU load",
    summary: "A runaway compute task uses nearly all available processor capacity.",
  },
  memory_leak: {
    label: "Memory filling up",
    summary: "An application keeps claiming memory without releasing it.",
  },
  disk_pressure: {
    label: "Disk running out of space",
    summary: "Log files or temporary data steadily fill up storage.",
  },
  network_congestion: {
    label: "Heavy network traffic",
    summary: "Unusually high network traffic slows down requests.",
  },
};

export const ACTION_LABELS: Record<string, { label: string; hint: string }> = {
  inspect_only: {
    label: "Record a simulated status check",
    hint: "Records a simulated check; it does not run commands on a real server.",
  },
  inspect_rack_cooling: {
    label: "Simulate a rack cooling check",
    hint: "Records a simulated check; no facilities equipment is contacted or changed.",
  },
  migrate_workload: {
    label: "Simulate moving workloads",
    hint: "Models a workload move; no real workload or server is changed.",
  },
  open_hardware_ticket: {
    label: "Record a simulated repair recommendation",
    hint: "Records a recommendation; no service ticket is created.",
  },
  raise_alert: {
    label: "Record a simulated alert",
    hint: "Records an alert action in activity history; no page or notification is sent.",
  },
  throttle_batch_job: {
    label: "Simulate reducing background load",
    hint: "Models lower server load; no real job or process is changed.",
  },
  restart_noncritical_service: {
    label: "Simulate a service restart",
    hint: "Models service recovery; no real service is restarted.",
  },
  clear_temp_cache: {
    label: "Simulate clearing a cache",
    hint: "Models lower disk usage; no real files are removed.",
  },
  rotate_logs: {
    label: "Simulate rotating logs",
    hint: "Models lower disk usage; no real logs are changed.",
  },
  scale_worker_pool: {
    label: "Simulate shifting server load",
    hint: "Models a load shift; no real instances or traffic are changed.",
  },
  quarantine_noisy_pod: {
    label: "Simulate isolating a workload",
    hint: "Models workload isolation; no real workload or server is changed.",
  },
};

export const CATEGORY_LABELS: Record<string, string> = {
  cooling_failure: "Rack cooling failure",
  thermal_hotspot: "Local overheating",
  fan_failure: "Fan hardware failure",
  disk_failing: "Failing disk drive",
  cpu_saturation: "High CPU load",
  host_vm_contention: "Shared hardware contention",
  memory_pressure: "High memory usage",
  memory_leak: "Memory leak",
  disk_pressure: "Low disk space",
  network_congestion: "Heavy network traffic",
  cascading_db_slowdown: "Upstream service slowdown",
  multivariate_anomaly: "Unusual combined activity",
  availability: "Server unreachable",
  healthy: "Operating normally",
};

export const METRIC_LABELS: Record<string, { label: string; unit: string }> = {
  cpu_percent: { label: "CPU usage", unit: "%" },
  ram_percent: { label: "Memory usage", unit: "%" },
  disk_percent: { label: "Disk space", unit: "%" },
  temperature_c: { label: "Temperature", unit: "°C" },
  fan_rpm: { label: "Fan speed", unit: "RPM" },
  disk_io_errors: { label: "Disk errors", unit: "" },
  net_sent_per_sec: { label: "Network upload", unit: "B/s" },
  net_recv_per_sec: { label: "Network download", unit: "B/s" },
  load_avg_1m: { label: "System load", unit: "" },
};

export const ROLE_LABELS: Record<string, string> = {
  frontend: "Web Frontend",
  api: "API Server",
  database: "Database",
  cache: "Cache",
  worker: "Background Worker",
};

export function humanizeFault(faultType: string): { label: string; summary: string } {
  return (
    FAULT_INFO[faultType] ?? {
      label: faultType.replace(/_/g, " "),
      summary: "Simulated server problem.",
    }
  );
}

export function humanizeAction(actionId: string): { label: string; hint: string } {
  return (
    ACTION_LABELS[actionId] ?? {
      label: actionId.replace(/_/g, " "),
      hint: "Suggested operational step.",
    }
  );
}

export function humanizeCategory(category?: string): string {
  if (!category) return "General issue";
  return CATEGORY_LABELS[category] ?? category.replace(/_/g, " ");
}

export function humanizeMetric(key: string): { label: string; unit: string } {
  return METRIC_LABELS[key] ?? { label: key.replace(/_/g, " "), unit: "" };
}

export function humanizeAlertSource(source: string): string {
  switch (source) {
    case "threshold":
      return "Limit exceeded";
    case "baseline_zscore":
      return "Sudden spike vs. normal";
    case "ml_isolation_forest":
      return "Unusual pattern detected";
    case "liveness":
      return "Server stopped reporting";
    default:
      return source.replace(/_/g, " ");
  }
}

export function humanizeRisk(risk: string): { label: string; tone: string } {
  switch (risk) {
    case "NONE":
      return { label: "No modeled infrastructure change", tone: "bg-emerald-50 text-emerald-800 border-emerald-200" };
    case "LOW":
      return { label: "Low risk", tone: "bg-sky-50 text-sky-800 border-sky-200" };
    case "MEDIUM":
      return { label: "Moderate risk", tone: "bg-amber-50 text-amber-800 border-amber-200" };
    case "HIGH":
      return { label: "High risk", tone: "bg-red-50 text-red-800 border-red-200" };
    default:
      return { label: risk, tone: "bg-slate-100 text-slate-700 border-slate-200" };
  }
}

export function humanizeOperatingMode(mode: string): { title: string; description: string } {
  switch (mode) {
    case "observe":
      return {
        title: "View-only mode",
        description: "Safe observation only. System changes cannot be executed automatically.",
      };
    case "simulate":
      return {
        title: "Test lab mode",
        description: "Fixes run safely on simulated servers only. Real servers remain protected.",
      };
    case "controlled":
      return {
        title: "Legacy mode (simulation only)",
        description: "Real machine control is disabled; only approved simulated actions are supported.",
      };
    default:
      return { title: mode, description: "Safety controls active." };
  }
}

export function humanizeExecutionMode(mode: string): string {
  switch (mode) {
    case "DRY_RUN_ONLY":
      return "Preview only";
    case "SIMULATED_EXECUTION":
      return "Safe to run in simulator";
    case "CONTROLLED_REAL_EXECUTION":
      return "Real machine control is disabled";
    case "BLOCKED":
      return "Blocked by safety policy";
    default:
      return mode;
  }
}

export function formatBytesPerSec(bps?: number | null): string {
  if (bps == null) return "—";
  if (bps < 1024) return `${Math.round(bps)} B/s`;
  if (bps < 1024 * 1024) return `${(bps / 1024).toFixed(1)} KB/s`;
  return `${(bps / (1024 * 1024)).toFixed(2)} MB/s`;
}

export function formatMetricValue(key: string, val: number): string {
  if (key === "net_sent_per_sec" || key === "net_recv_per_sec") {
    return formatBytesPerSec(val);
  }
  if (key === "fan_rpm") return `${Math.round(val)} RPM`;
  if (key === "temperature_c") return `${val.toFixed(1)}°C`;
  if (key === "disk_io_errors") return `${Math.round(val)}`;
  if (key === "load_avg_1m") return val.toFixed(2);
  return `${val.toFixed(1)}%`;
}

export function formatRelativeTime(iso?: string | null): string {
  if (!iso) return "never";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "unknown";
  const diffSec = Math.max(0, Math.floor((Date.now() - dt.getTime()) / 1000));
  if (diffSec < 5) return "just now";
  if (diffSec < 60) return `${diffSec}s ago`;
  const diffMin = Math.floor(diffSec / 60);
  if (diffMin < 60) return `${diffMin}m ago`;
  const diffHr = Math.floor(diffMin / 60);
  if (diffHr < 24) return `${diffHr}h ago`;
  return dt.toLocaleDateString();
}

export function formatExactTimestamp(iso?: string | null): string {
  if (!iso) return "Unknown time";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "Unknown time";
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

export function humanizeSeverity(severity?: string | null): {
  label: string;
  pill: string;
  dot: string;
} {
  switch ((severity ?? "").toUpperCase()) {
    case "CRITICAL":
      return {
        label: "Critical",
        pill: "border-red-200 bg-red-50 text-red-800",
        dot: "bg-red-600",
      };
    case "WARNING":
      return {
        label: "Warning",
        pill: "border-amber-200 bg-amber-50 text-amber-800",
        dot: "bg-amber-500",
      };
    default:
      return {
        label: severity === "INFO" ? "Normal" : severity || "Info",
        pill: "border-slate-200 bg-slate-50 text-slate-700",
        dot: "bg-slate-400",
      };
  }
}

export function humanizeIncidentStatus(status?: string | null): {
  label: string;
  pill: string;
} {
  switch ((status ?? "").toUpperCase()) {
    case "RESOLVED":
      return { label: "Resolved", pill: "border-emerald-200 bg-emerald-50 text-emerald-800" };
    case "MITIGATED":
      return { label: "Mitigated", pill: "border-teal-200 bg-teal-50 text-teal-800" };
    case "NO_INCIDENT":
      return { label: "Healthy", pill: "border-slate-200 bg-slate-100 text-slate-700" };
    default:
      return { label: "Needs Action", pill: "border-amber-200 bg-amber-50 text-amber-900" };
  }
}

export function formatScenarioName(episodeId: string): string {
  const clean = episodeId.replace(/^ep_\d+_/, "").replace(/_\d+$/, "");
  return FAULT_INFO[clean]?.label ?? clean.replace(/_/g, " ");
}

export function humanizeAuditEntry(actor: string, action: string, detail: Record<string, unknown>): string {
  const machine = detail.machine_id ? String(detail.machine_id) : detail.hostname ? String(detail.hostname) : "";
  const fault = detail.fault_type ? humanizeFault(String(detail.fault_type)).label : "";
  const act = detail.action_id ? humanizeAction(String(detail.action_id)).label : "";

  switch (action) {
    case "simulator_started":
      return `Started auto-run simulation (every ${detail.interval_seconds ?? 3}s)`;
    case "simulator_stopped":
      return "Paused auto-run simulation";
    case "simulator_reset":
      return "Cleared all active simulated problems";
    case "simulator_fault_injected":
      return `Simulated "${fault}" on ${detail.target_machine_id ?? machine}`;
    case "simulated_remediation_executed":
      if (detail.fault_cleared) return `Applied simulated "${act}" on ${machine} — modeled problem cleared`;
      if (detail.fault_mitigated) return `Applied simulated "${act}" on ${machine} — modeled impact reduced`;
      return `Recorded simulated "${act}" on ${machine}`;
    case "safety_approved_simulated_action":
      return `Approved "${act}" for simulated server ${machine}`;
    case "simulator_action_rejected":
      return `Rejected or held "${act}" on ${machine}`;
    case "incident_investigated":
      return `Diagnosed ${machine} (${detail.severity ?? "INFO"})`;
    case "machine_registered":
      return `Registered server ${detail.hostname ?? machine}`;
    case "machine_removed":
      return `Removed server ${detail.hostname ?? machine}`;
    case "incident_resolved":
      return `Marked diagnosis for ${machine || "server"} as resolved`;
    case "operating_mode_changed":
      return `Switched safety mode to ${detail.operating_mode === "simulate" ? "Test lab mode" : "View-only mode"}`;
    case "alert_opened":
      return `Opened ${String(detail.severity ?? "").toLowerCase()} alert on ${machine}`;
    case "alert_auto_resolved":
      return `Auto-resolved alert on ${machine} after readings normalized`;
    case "alert_acknowledged":
      return "Marked alert as seen";
    case "alert_resolved":
      return "Marked alert as resolved";
    case "safety_blocked_real_remediation":
    case "safety_blocked_real_machine_action":
    case "safety_blocked_blast_radius":
    case "safety_blocked_unknown_action":
      return `Safety check blocked "${act || "action"}" on ${machine || "server"}`;
    default:
      return `${actor}: ${action.replace(/_/g, " ")}${machine ? ` (${machine})` : ""}`;
  }
}
