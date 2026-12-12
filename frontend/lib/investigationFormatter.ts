import { IncidentRecord, PlanStep, ToolCall } from "../services/api";
import {
  formatBytesPerSec,
  humanizeAction,
  humanizeCategory,
  humanizeExecutionMode,
  humanizeMetric,
} from "./humanize";

export type StructuredNarrativeBlock = {
  heading?: string;
  paragraphs: string[];
  bullets: string[];
};

export type StructuredInvestigationReport = {
  incidentSummary: {
    headline: string;
    paragraphs: string[];
    observedMetrics: { label: string; value: string }[];
  };
  possibleCause: {
    title: string;
    categoryLabel: string;
    explanationParagraphs: string[];
    alternativeCauses: { cause: string; categoryLabel: string; confidencePct: number }[];
  };
  supportingEvidence: string[];
  recommendedActions: {
    stepNumber: number;
    actionId: string;
    title: string;
    description: string;
    risk: string;
    reversible: boolean;
    rollback: string;
    step: PlanStep;
  }[];
  confidenceAndLimitations: {
    confidencePct: number | null;
    confidenceLabel: string;
    confirmedItems: string[];
    uncertainItems: string[];
    methodLabel: string;
    methodDetail: string;
  };
};

export type InvestigationStageStatus = "completed" | "skipped" | "limited" | "unavailable" | "in_progress" | "pending";

export type InvestigationStage = {
  id: string;
  title: string;
  status: InvestigationStageStatus;
  statusLabel: string;
  summary: string;
  details: string[];
  toolActivities: {
    id: string;
    title: string;
    statusLabel: string;
    summary: string;
    findings: string[];
  }[];
};

export type ActivityEvent = {
  id: string;
  timestamp: string | null;
  title: string;
  description: string;
  tone: "neutral" | "info" | "success" | "warning";
};

function cleanSentence(s: string): string {
  return s.replace(/\s+/g, " ").trim();
}

/** Split plain text or markdown-ish narrative into clean paragraphs and bullets without inventing facts. */
export function splitNarrativeIntoReadableParts(text?: string | null): {
  paragraphs: string[];
  bullets: string[];
} {
  if (!text || !text.trim()) return { paragraphs: [], bullets: [] };
  const lines = text
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter(Boolean);

  const paragraphs: string[] = [];
  const bullets: string[] = [];

  for (const line of lines) {
    if (/^[-*•]\s+/.test(line) || /^\d+[.)]\s+/.test(line)) {
      bullets.push(line.replace(/^([-*•]|\d+[.)])\s+/, "").trim());
      continue;
    }
    if (line.startsWith("#")) {
      paragraphs.push(line.replace(/^#+\s*/, "").trim());
      continue;
    }
    // If a single long paragraph has 3+ sentences, split into readable 2-sentence paragraphs
    const sentences = line.match(/[^.!?]+[.!?]+(?=\s|$)/g);
    if (sentences && sentences.length >= 3) {
      for (let i = 0; i < sentences.length; i += 2) {
        const chunk = sentences.slice(i, i + 2).join(" ").trim();
        if (chunk) paragraphs.push(chunk);
      }
    } else {
      paragraphs.push(line);
    }
  }

  return { paragraphs, bullets };
}

/** Humanize raw backend evidence strings so operators never see raw key=value or tool_name: prefixes. */
export function humanizeEvidenceLine(raw: string): string {
  let s = cleanSentence(raw);
  if (!s) return "";

  // Strip internal tool_name: prefix if present
  const toolPrefixMatch = s.match(
    /^(get_machine_snapshot|get_rack_status|get_dependency_impact|get_cross_machine_correlations|find_similar_incidents|lookup_runbook):\s*(.+)$/i
  );
  if (toolPrefixMatch) {
    s = toolPrefixMatch[2].trim();
  }

  // Translate common raw metric tokens
  s = s
    .replace(/^CPU=([\d.]+)%$/i, "CPU usage is elevated at $1%.")
    .replace(/^RAM=([\d.]+)%$/i, "Memory usage is elevated at $1%.")
    .replace(/^Disk=([\d.]+)%$/i, "Disk space usage is at $1%.")
    .replace(/^Temperature=([\d.]+)C$/i, "Server temperature is $1°C.")
    .replace(/^Fan speed=([\d.]+) RPM$/i, "Cooling fan speed is $1 RPM.")
    .replace(/^Disk I\/O errors=(\d+)$/i, "Detected $1 disk read/write errors.")
    .replace(/^cpu percent:\s*([\d.]+)\.?$/i, "Current CPU usage is $1%.")
    .replace(/^ram percent:\s*([\d.]+)\.?$/i, "Current memory usage is $1%.")
    .replace(/^disk percent:\s*([\d.]+)\.?$/i, "Current disk space usage is $1%.")
    .replace(/^temperature c:\s*([\d.]+)\.?$/i, "Server temperature reading is $1°C.")
    .replace(/^fan rpm:\s*([\d.]+)\.?$/i, "Cooling fan speed is $1 RPM.")
    .replace(/^disk io errors:\s*(\d+)\.?$/i, "Recorded $1 disk I/O errors.")
    .replace(/^net sent per sec:\s*([\d.]+)\.?$/i, (_, v) => `Outbound network traffic is ${formatBytesPerSec(Number(v))}.`)
    .replace(/^net recv per sec:\s*([\d.]+)\.?$/i, (_, v) => `Inbound network traffic is ${formatBytesPerSec(Number(v))}.`)
    .replace(/^Server health:\s*(\w+)\.?$/i, (_, st) => `Server health check status: ${st.toLowerCase()}.`)
    .replace(
      /^(\w+) differs from its recent baseline \(z=([+-]?[\d.]+)\)\.?$/i,
      (_, feat, z) => `${humanizeMetric(feat).label} is noticeably outside its normal range (${z} standard deviations from baseline).`
    );

  // Clean up "History: " phrasing
  s = s.replace(/^History:\s*/i, "Historical comparison: ");

  // Ensure sentence ends cleanly
  if (s && !/[.!?]$/.test(s)) {
    s += ".";
  }
  return s;
}

function extractMetricsFromIncident(inc: IncidentRecord): { label: string; value: string }[] {
  const sym = (inc.symptoms ?? {}) as Record<string, unknown>;
  const out: { label: string; value: string }[] = [];
  const addNum = (key: string, label: string, format: (n: number) => string) => {
    const val = sym[key];
    if (typeof val === "number" && Number.isFinite(val)) {
      out.push({ label, value: format(val) });
    }
  };
  addNum("cpu_percent", "CPU Usage", (n) => `${n.toFixed(1)}%`);
  addNum("ram_percent", "Memory Usage", (n) => `${n.toFixed(1)}%`);
  addNum("disk_percent", "Disk Usage", (n) => `${n.toFixed(1)}%`);
  addNum("temperature_c", "Temperature", (n) => `${n.toFixed(1)}°C`);
  addNum("fan_rpm", "Fan Speed", (n) => `${Math.round(n)} RPM`);
  addNum("disk_io_errors", "Disk Errors", (n) => `${Math.round(n)}`);
  return out;
}

/** Try to parse JSON or partial JSON preview cleanly without throwing. */
function safeParsePreview(preview: string): Record<string, unknown> | null {
  if (!preview || !preview.trim().startsWith("{")) return null;
  try {
    return JSON.parse(preview) as Record<string, unknown>;
  } catch {
    return null;
  }
}

function extractStringArrayField(preview: string, field: string): string[] {
  const parsed = safeParsePreview(preview);
  if (parsed && Array.isArray(parsed[field])) {
    return parsed[field].map((x) => String(x)).filter(Boolean);
  }
  const match = preview.match(new RegExp(`"${field}"\\s*:\\s*\\[([^\\]]*)\\]`));
  if (!match) return [];
  const items = match[1].match(/"([^"]+)"/g);
  return items ? items.map((x) => x.replace(/^"|"$/g, "")) : [];
}

function extractScalarField(preview: string, field: string): string | null {
  const parsed = safeParsePreview(preview);
  if (parsed && parsed[field] !== undefined && parsed[field] !== null) {
    return String(parsed[field]);
  }
  const match = preview.match(new RegExp(`"${field}"\\s*:\\s*("([^"]*)"|([0-9.]+|true|false|null))`));
  if (!match) return null;
  return match[2] ?? match[3] ?? null;
}

export function summarizeToolCall(call: ToolCall): {
  title: string;
  statusLabel: string;
  summary: string;
  findings: string[];
} {
  const preview = call.result_preview ?? "";
  const statusLabel = call.ok ? "Completed" : "Unavailable";

  switch (call.tool) {
    case "get_machine_snapshot": {
      const status = extractScalarField(preview, "status");
      const cpu = extractScalarField(preview, "cpu_percent");
      const ram = extractScalarField(preview, "ram_percent");
      const temp = extractScalarField(preview, "temperature_c");
      const findings: string[] = [];
      if (status) findings.push(`Server status reported as ${status.toLowerCase()}.`);
      if (cpu) findings.push(`CPU usage measured at ${Number(cpu).toFixed(1)}%.`);
      if (ram) findings.push(`Memory usage measured at ${Number(ram).toFixed(1)}%.`);
      if (temp) findings.push(`Temperature reading at ${Number(temp).toFixed(1)}°C.`);
      return {
        title: "Checking server health & current readings",
        statusLabel,
        summary: "Collected live metrics, hardware sensors, and active alerts for this server.",
        findings: findings.length > 0 ? findings : ["Server health snapshot was captured."],
      };
    }

    case "get_rack_status": {
      const rack = extractScalarField(preview, "rack");
      const notes = extractStringArrayField(preview, "notes");
      const peersHot = extractScalarField(preview, "peers_hot");
      const peersTotal = extractScalarField(preview, "peers_total");
      const findings = [...notes];
      if (findings.length === 0 && rack) {
        findings.push(
          peersHot === "0"
            ? `Other servers in ${rack} (${peersTotal ?? "0"} peers) are operating at normal temperatures.`
            : `Checked ${peersTotal ?? "nearby"} servers in ${rack}.`
        );
      }
      return {
        title: "Checking rack cooling & nearby servers",
        statusLabel,
        summary: rack
          ? `Compared temperatures across servers sharing ${rack}.`
          : "Checked whether this server shares a rack cooling domain.",
        findings: findings.length > 0 ? findings : ["No rack-wide overheating pattern detected."],
      };
    }

    case "get_dependency_impact": {
      const notes = extractStringArrayField(preview, "notes");
      const upstream = extractStringArrayField(preview, "upstream_root_candidates");
      const downstream = extractStringArrayField(preview, "downstream_alerting");
      const findings = [...notes];
      if (upstream.length > 0 && findings.length === 0) {
        findings.push(`Upstream service(s) showing issues: ${upstream.join(", ")}.`);
      }
      if (downstream.length > 0 && findings.length === 0) {
        findings.push(`Dependent services also alerting: ${downstream.join(", ")}.`);
      }
      return {
        title: "Checking connected services",
        statusLabel,
        summary: "Traced upstream dependencies and downstream services for cascading failures.",
        findings: findings.length > 0 ? findings : ["No upstream or downstream cascading alert chain detected."],
      };
    }

    case "get_cross_machine_correlations": {
      const notes = extractStringArrayField(preview, "notes");
      const shared = extractScalarField(preview, "shared_host_contention");
      const findings = [...notes];
      if (shared === "true") {
        findings.push("Detected resource contention on shared physical hardware.");
      }
      return {
        title: "Comparing related servers",
        statusLabel,
        summary: "Checked whether CPU or memory spikes match other servers in the fleet.",
        findings: findings.length > 0 ? findings : ["No strong cross-server resource correlation found."],
      };
    }

    case "find_similar_incidents": {
      const parsed = safeParsePreview(preview);
      const matches = parsed && Array.isArray(parsed.matches) ? parsed.matches : [];
      const findings: string[] = [];
      if (matches.length > 0) {
        for (const m of matches.slice(0, 3)) {
          const item = m as Record<string, unknown>;
          const cat = humanizeCategory(String(item.category ?? ""));
          const sim = typeof item.similarity === "number" ? `${Math.round(item.similarity * 100)}% match` : "match";
          findings.push(`${cat} (${sim}): ${String(item.root_cause ?? "Past incident recorded")}`);
        }
      } else {
        const count = (preview.match(/"incident_id"/g) ?? []).length;
        if (count > 0) {
          findings.push(`Found ${count} comparable historical incident(s) with matching symptoms.`);
        }
      }
      return {
        title: "Searching previous incidents",
        statusLabel,
        summary: "Compared current symptoms against past incidents and verified resolutions.",
        findings: findings.length > 0 ? findings : ["Historical incident memory was searched for matching symptom patterns."],
      };
    }

    case "lookup_runbook": {
      const title = extractScalarField(preview, "title");
      const summaryText = extractScalarField(preview, "summary");
      const eta = extractScalarField(preview, "expected_resolution_minutes");
      const findings: string[] = [];
      if (title) findings.push(`Matched troubleshooting guide: ${title}.`);
      if (summaryText) findings.push(summaryText);
      if (eta) findings.push(`Typical resolution window: about ${eta} minutes.`);
      return {
        title: "Reviewing troubleshooting guide",
        statusLabel,
        summary: "Looked up standard operational checks and safe recovery steps.",
        findings: findings.length > 0 ? findings : ["Checked standard troubleshooting procedures."],
      };
    }

    default:
      return {
        title: call.tool.replace(/_/g, " "),
        statusLabel,
        summary: "Executed read-only diagnostic check.",
        findings: call.ok ? ["Diagnostic check completed."] : ["Check could not be completed."],
      };
  }
}

/** Build the 5 required structured report sections from a real IncidentRecord. */
export function formatIncidentReport(inc: IncidentRecord): StructuredInvestigationReport {
  const isHealthy = inc.status === "NO_INCIDENT" || inc.primary_category === "healthy";
  const categoryLabel = humanizeCategory(inc.primary_category);
  const relatedCount = inc.related_alerts?.length ?? 0;

  // 1. Incident Summary (avoid raw concatenated "[SIMULATED] host: CRITICAL. Possible cause: ...")
  const narrativeParts = splitNarrativeIntoReadableParts(inc.llm_narrative);
  const summaryHeadline = isHealthy
    ? `${inc.hostname} is currently operating within normal thresholds.`
    : `${inc.severity === "CRITICAL" ? "Critical issue" : "Warning"} detected on ${inc.hostname} (${
        inc.data_source === "REAL" ? "Real server" : "Simulated server"
      }).`;

  const summaryParagraphs: string[] = [];
  if (narrativeParts.paragraphs.length > 0) {
    summaryParagraphs.push(...narrativeParts.paragraphs);
  } else if (isHealthy) {
    summaryParagraphs.push(
      `All monitored readings on ${inc.hostname} are within expected limits and no active alerts require action.`
    );
  } else {
    summaryParagraphs.push(
      `The investigation reviewed ${inc.hostname}'s current resource readings, hardware sensors${
        relatedCount > 0 ? `, and ${relatedCount} active alert${relatedCount === 1 ? "" : "s"}` : ""
      }.`
    );
    if (inc.correlation_summary?.notes?.length) {
      summaryParagraphs.push(inc.correlation_summary.notes[0]);
    }
  }

  // 2. Possible Cause
  const causeParagraphs: string[] = [];
  if (inc.runbook?.summary && !isHealthy) {
    causeParagraphs.push(inc.runbook.summary);
  }
  if (narrativeParts.bullets.length > 0) {
    causeParagraphs.push(...narrativeParts.bullets);
  }
  if (inc.correlation_summary?.rack_status?.rack_thermal_event && inc.correlation_summary.rack_status.rack) {
    const rs = inc.correlation_summary.rack_status;
    causeParagraphs.push(
      `${rs.peers_hot + 1} of ${rs.peers_total + 1} servers in ${rs.rack} are running hot simultaneously, pointing to a shared rack cooling or airflow problem rather than a single server fault.`
    );
  }
  if (inc.correlation_summary?.dependency_impact?.upstream_root_candidates?.length) {
    causeParagraphs.push(
      `Upstream service degradation on ${inc.correlation_summary.dependency_impact.upstream_root_candidates.join(
        ", "
      )} appears to be driving downstream load on this server.`
    );
  }
  if (causeParagraphs.length === 0 && !isHealthy) {
    causeParagraphs.push(
      `Telemetry and alert patterns align most closely with ${categoryLabel.toLowerCase()}.`
    );
  }

  const alternativeCauses = (inc.hypotheses ?? [])
    .slice(1, 4)
    .map((h) => ({
      cause: h.cause,
      categoryLabel: humanizeCategory(h.category),
      confidencePct: Math.round(h.confidence * 100),
    }));

  // 3. Supporting Evidence (deduplicated, humanized)
  const rawEvidence: string[] = [];
  if (Array.isArray(inc.evidence)) rawEvidence.push(...inc.evidence);
  const anomReasons = inc.anomaly_summary?.reasons;
  if (Array.isArray(anomReasons)) {
    for (const r of anomReasons) {
      if (typeof r === "string") rawEvidence.push(r);
    }
  }
  if (inc.correlation_summary?.notes) {
    rawEvidence.push(...inc.correlation_summary.notes);
  }
  if (inc.related_alerts?.length) {
    for (const a of inc.related_alerts) {
      rawEvidence.push(`Active ${a.severity.toLowerCase()} alert: ${a.title}`);
    }
  }
  if (inc.similar_incidents?.length) {
    const top = inc.similar_incidents[0];
    rawEvidence.push(
      `Historical comparison: Similar past case (${humanizeCategory(top.category)}, ${Math.round(
        top.similarity * 100
      )}% match) had root cause "${top.root_cause}".`
    );
  }

  const seenEv = new Set<string>();
  const supportingEvidence: string[] = [];
  for (const item of rawEvidence) {
    const cleaned = humanizeEvidenceLine(item);
    const key = cleaned.toLowerCase();
    if (cleaned && !seenEv.has(key)) {
      seenEv.add(key);
      supportingEvidence.push(cleaned);
    }
  }

  // 4. Recommended Actions (numbered interactive steps)
  const steps: PlanStep[] =
    inc.remediation_plan.steps && inc.remediation_plan.steps.length > 0
      ? inc.remediation_plan.steps
      : [
          {
            action_id: inc.remediation_plan.recommended_action,
            description: inc.remediation_plan.description,
            risk: inc.remediation_plan.risk,
            reversible: inc.remediation_plan.reversible,
            rollback: inc.remediation_plan.rollback,
            safety_decision: inc.remediation_plan.safety_decision,
          },
        ];

  const recommendedActions = steps.map((st, idx) => ({
    stepNumber: idx + 1,
    actionId: st.action_id,
    title: humanizeAction(st.action_id).label,
    description: st.description,
    risk: st.risk,
    reversible: st.reversible,
    rollback: st.rollback,
    step: st,
  }));

  // 5. Confidence and Limitations
  const hasMeaningfulConfidence = typeof inc.confidence === "number" && inc.confidence > 0 && inc.primary_category !== "unknown";
  const confidencePct = hasMeaningfulConfidence ? Math.round(inc.confidence * 100) : null;
  const confidenceLabel =
    confidencePct === null
      ? "Insufficient evidence"
      : confidencePct >= 85
        ? "High confidence"
        : confidencePct >= 65
          ? "Moderate confidence"
          : "Low confidence";

  const confirmedItems: string[] = [];
  const toolCallsOk = (inc.tool_calls ?? []).filter((t) => t.ok);
  const toolCallsFailed = (inc.tool_calls ?? []).filter((t) => !t.ok);
  confirmedItems.push(`Live metrics and health status were collected directly from ${inc.hostname}.`);
  if (relatedCount > 0) {
    confirmedItems.push(`${relatedCount} active alert${relatedCount === 1 ? " was" : "s were"} verified for this server.`);
  }
  if (toolCallsOk.length > 0) {
    confirmedItems.push(`${toolCallsOk.length} read-only diagnostic check${toolCallsOk.length === 1 ? "" : "s"} completed successfully.`);
  }
  if (inc.similar_incidents && inc.similar_incidents.length > 0) {
    confirmedItems.push(`Compared against ${inc.similar_incidents.length} similar historical incident(s).`);
  }

  const uncertainItems: string[] = [];
  uncertainItems.push("The identified cause is an evidence-based hypothesis until verified by an operator or physical check.");
  if (inc.remediation_plan.target_note) {
    uncertainItems.push(inc.remediation_plan.target_note);
  }
  if (toolCallsFailed.length > 0) {
    uncertainItems.push(
      `${toolCallsFailed.length} diagnostic check(s) could not return data (${toolCallsFailed
        .map((c) => c.tool.replace(/_/g, " "))
        .join(", ")}).`
    );
  }
  if (inc.data_source === "REAL") {
    uncertainItems.push("Automated remediation is disabled for real servers; recommended actions must be carried out manually.");
  }
  if (inc.analysis_error) {
    uncertainItems.push("AI model response was unavailable or incomplete, so deterministic triage rules were applied.");
  }

  const isLLM = inc.analysis_method === "llm_tool_calling";
  return {
    incidentSummary: {
      headline: summaryHeadline,
      paragraphs: summaryParagraphs,
      observedMetrics: extractMetricsFromIncident(inc),
    },
    possibleCause: {
      title: inc.primary_cause || "Cause could not be determined",
      categoryLabel,
      explanationParagraphs: causeParagraphs,
      alternativeCauses,
    },
    supportingEvidence,
    recommendedActions,
    confidenceAndLimitations: {
      confidencePct,
      confidenceLabel,
      confirmedItems,
      uncertainItems,
      methodLabel: isLLM ? "AI Tool-Calling Investigation" : "Rules-Based Diagnostic Fallback",
      methodDetail: isLLM
        ? "The AI assistant selected relevant read-only diagnostic tools and grounded its conclusion in verified outputs."
        : "Deterministic triage rules analyzed telemetry, rack peers, dependencies, and past incidents.",
    },
  };
}

/** Build the interactive Investigation Progress stages from real backend trace & tool calls. */
export function buildInvestigationStages(inc: IncidentRecord): InvestigationStage[] {
  const calls = inc.tool_calls ?? [];
  const alerts = inc.related_alerts ?? [];
  const findCall = (name: string) => calls.find((c) => c.tool === name);
  const toActivity = (c: ToolCall, idx: number) => {
    const s = summarizeToolCall(c);
    return { id: `${c.tool}-${idx}`, ...s };
  };

  // Stage 1: Alerts received
  const stage1: InvestigationStage = {
    id: "alerts_received",
    title: "Alerts received",
    status: "completed",
    statusLabel: alerts.length > 0 ? `${alerts.length} active` : "Checked",
    summary:
      alerts.length > 0
        ? `Received ${alerts.length} active alert${alerts.length === 1 ? "" : "s"} for ${inc.hostname}.`
        : `Checked alert queue for ${inc.hostname}; no open alerts were firing.`,
    details:
      alerts.length > 0
        ? alerts.map((a) => `${a.severity}: ${a.title}`)
        : ["No active alerts needed triage on this server."],
    toolActivities: [],
  };

  // Stage 2: Server information retrieved
  const snapCall = findCall("get_machine_snapshot");
  const monTrace = inc.reasoning_trace.find((t) => t.agent === "monitoring");
  const metricPills = extractMetricsFromIncident(inc).map((m) => `${m.label}: ${m.value}`);
  const stage2: InvestigationStage = {
    id: "server_info",
    title: "Server information retrieved",
    status: snapCall ? (snapCall.ok ? "completed" : "unavailable") : monTrace ? "completed" : "skipped",
    statusLabel: "Completed",
    summary: `Retrieved live metrics, hardware sensors, and recent history for ${inc.hostname}.`,
    details: metricPills.length > 0 ? metricPills : ["Snapshot and health score evaluated."],
    toolActivities: snapCall ? [toActivity(snapCall, 0)] : [],
  };

  // Stage 3: Related alerts & infrastructure context identified
  const corrCalls = calls.filter((c) =>
    ["get_rack_status", "get_dependency_impact", "get_cross_machine_correlations"].includes(c.tool)
  );
  const corrNotes = inc.correlation_summary?.notes ?? [];
  const stage3: InvestigationStage = {
    id: "related_alerts",
    title: "Related alerts & context identified",
    status:
      corrCalls.length === 0
        ? "skipped"
        : corrCalls.some((c) => c.ok)
          ? "completed"
          : "unavailable",
    statusLabel:
      corrCalls.length === 0
        ? "Not needed"
        : corrNotes.length > 0
          ? `${corrNotes.length} finding${corrNotes.length === 1 ? "" : "s"}`
          : "Checked",
    summary:
      corrCalls.length === 0
        ? "Cross-server correlation checks were not invoked for this investigation."
        : corrNotes.length > 0
          ? corrNotes[0]
          : "Checked nearby servers in the same rack, connected services, and peer load patterns.",
    details:
      corrNotes.length > 0
        ? corrNotes
        : ["No rack-wide overheating, shared-host contention, or cascading dependency alerts were found."],
    toolActivities: corrCalls.map((c, idx) => toActivity(c, idx)),
  };

  // Stage 4: Historical incidents searched
  const simCall = findCall("find_similar_incidents");
  const simCount = inc.similar_incidents?.length ?? 0;
  const stage4: InvestigationStage = {
    id: "historical_search",
    title: "Historical incidents searched",
    status: simCall ? (simCall.ok ? "completed" : "unavailable") : simCount > 0 ? "completed" : "skipped",
    statusLabel: simCount > 0 ? `${simCount} match${simCount === 1 ? "" : "es"}` : simCall ? "Checked" : "Skipped",
    summary:
      simCount > 0
        ? `Found ${simCount} similar past incident${simCount === 1 ? "" : "s"} to compare causes and resolutions.`
        : simCall
          ? "Searched historical incidents; no closely matching past cases were found."
          : "Historical search was not executed.",
    details:
      simCount > 0
        ? (inc.similar_incidents ?? []).map(
            (s) =>
              `${humanizeCategory(s.category)} (${Math.round(s.similarity * 100)}% match) — ${s.root_cause}`
          )
        : ["No closely matching historical incidents available."],
    toolActivities: simCall ? [toActivity(simCall, 0)] : [],
  };

  // Stage 5: Possible causes identified
  const hasCause = Boolean(inc.primary_cause) && inc.primary_category !== "unknown";
  const stage5: InvestigationStage = {
    id: "causes_identified",
    title: "Possible causes identified",
    status: hasCause ? "completed" : "limited",
    statusLabel: hasCause && inc.confidence > 0 ? `${Math.round(inc.confidence * 100)}% confidence` : "Assessed",
    summary: hasCause
      ? `Most likely cause: ${inc.primary_cause}`
      : "Available evidence was insufficient to narrow down a specific cause.",
    details:
      inc.hypotheses.length > 0
        ? inc.hypotheses.map((h) => `${h.cause} (${Math.round(h.confidence * 100)}% confidence)`)
        : [inc.primary_cause],
    toolActivities: [],
  };

  // Stage 6: Recommendations generated
  const runbookCall = findCall("lookup_runbook");
  const stepCount = inc.remediation_plan.steps?.length ?? 1;
  const stage6: InvestigationStage = {
    id: "recommendations_generated",
    title: "Recommendations generated",
    status: "completed",
    statusLabel: `${stepCount} step${stepCount === 1 ? "" : "s"}`,
    summary: `Prepared ${stepCount} recommended action${stepCount === 1 ? "" : "s"} (${humanizeExecutionMode(
      inc.remediation_plan.safety_decision.execution_mode
    )}).`,
    details: [
      `Primary recommendation: ${humanizeAction(inc.remediation_plan.recommended_action).label}.`,
      inc.remediation_plan.safety_decision.reason,
      ...(inc.runbook ? [`Matched troubleshooting guide: ${inc.runbook.title}.`] : []),
    ],
    toolActivities: runbookCall ? [toActivity(runbookCall, 0)] : [],
  };

  return [stage1, stage2, stage3, stage4, stage5, stage6];
}

/** Build a clean chronological Activity History list from real incident records. */
export function buildActivityTimeline(inc: IncidentRecord): ActivityEvent[] {
  const events: ActivityEvent[] = [];

  events.push({
    id: "detected",
    timestamp: inc.created_at,
    title: "Incident investigation started",
    description: `Evaluated ${inc.hostname} (${inc.severity.toLowerCase()} severity) with ${
      inc.related_alerts?.length ?? 0
    } active alert(s).`,
    tone: inc.severity === "CRITICAL" ? "warning" : "info",
  });

  events.push({
    id: "analyzed",
    timestamp: inc.created_at,
    title: "AI investigation completed",
    description: `Identified "${inc.primary_cause}" using ${
      inc.analysis_method === "llm_tool_calling" ? "AI tool-calling" : "rules-based analysis"
    }.`,
    tone: "neutral",
  });

  const execHistory = inc.remediation_plan.execution_history ?? [];
  execHistory.forEach((entry, idx) => {
    events.push({
      id: `exec-${idx}-${entry.recorded_at}`,
      timestamp: entry.recorded_at,
      title: `${humanizeAction(entry.action_id).label}`,
      description: `Approved by ${entry.approved_by}. ${entry.outcome}`,
      tone: entry.effective || entry.executed ? "success" : "warning",
    });
  });

  if (inc.status === "RESOLVED") {
    events.push({
      id: "resolved",
      timestamp: inc.resolved_at ?? inc.updated_at ?? inc.created_at,
      title: "Incident marked as resolved",
      description: `Operator closed the incident for ${inc.hostname}.`,
      tone: "success",
    });
  }

  return events;
}
