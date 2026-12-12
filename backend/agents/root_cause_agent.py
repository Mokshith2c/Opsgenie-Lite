"""Build an evidence-grounded incident hypothesis from read-only tool results."""
from __future__ import annotations

import json
import math
from typing import Any

from ..services.health import resolve_machine_thresholds
from ..ml.baseline import compute_machine_baseline, score_against_baseline
from ..services.incident_memory import IncidentMemory
from ..tools.ops_tools import build_symptoms
from ..tools.registry import compact, execute_tool
from .evidence_planner import gather_evidence

# Runbook category used for hypothesis categories that have no runbook of their own
RUNBOOK_ALIAS = {
    "memory_pressure": "memory_leak",
    "thermal_hotspot": "fan_failure",
    "multivariate_anomaly": "cpu_saturation",
    "availability": "host_vm_contention",
}
# Hypothesis category -> category label used in incident history
HISTORY_ALIAS = {"memory_pressure": "memory_leak", "thermal_hotspot": "fan_failure"}
UNKNOWN_CAUSE = "Not enough verified evidence to identify a likely cause."


def _tool_evidence(tool: str, result: dict[str, Any]) -> list[str]:
    if tool == "get_machine_snapshot":
        latest = result.get("latest") or {}
        health = result.get("health") or {}
        facts = [f"Server health: {health.get('status', 'unknown')}."]
        facts.extend(
            f"{name.replace('_', ' ')}: {latest[name]}."
            for name in (
                "cpu_percent", "ram_percent", "disk_percent", "net_sent_per_sec",
                "net_recv_per_sec", "temperature_c", "fan_rpm", "disk_io_errors",
            )
            if latest.get(name) is not None
        )
        facts.extend(
            f"Active alert: {alert.get('title', 'unknown alert')}."
            for alert in result.get("open_alerts", [])
        )
        return facts
    if tool == "get_rack_status":
        return list(result.get("notes") or []) or ["No rack-wide temperature pattern was found."]
    if tool == "get_dependency_impact":
        return list(result.get("notes") or []) or ["No alerting dependency chain was found."]
    if tool == "get_cross_machine_correlations":
        return list(result.get("notes") or []) or ["No strong cross-server correlation was found."]
    if tool == "find_similar_incidents":
        return [
            f"Past case {item.get('incident_id')}: {item.get('category')} — "
            f"{item.get('root_cause') or 'cause not recorded'} "
            f"(similarity {item.get('similarity', 0):.2f}; outcome {item.get('outcome') or 'not recorded'})."
            for item in result.get("matches", [])
        ] or ["No closely matching historical incidents were found."]
    if tool == "lookup_runbook":
        if not result.get("found"):
            return ["No matching troubleshooting procedure was found."]
        return [f"{result.get('title', 'Procedure')}: {result.get('summary', '')}".strip()]
    return []


def _parse_llm_analysis(text: str, bundle: dict[str, Any], memory: IncidentMemory) -> dict[str, Any]:
    try:
        result = json.loads(text)
    except (TypeError, ValueError):
        return {"error": "The AI response was not valid structured analysis."}
    if not isinstance(result, dict):
        return {"error": "The AI response was not a structured object."}

    cause = result.get("possible_cause")
    category = result.get("category")
    refs = result.get("evidence_refs")
    confidence = result.get("confidence")
    if not isinstance(cause, str) or not cause.strip() or not isinstance(category, str):
        return {"error": "The AI response did not identify a usable possible cause."}
    if category not in set(memory.runbooks) | {
        "memory_pressure", "thermal_hotspot", "multivariate_anomaly", "availability", "healthy", "unknown"
    }:
        return {"error": "The AI selected a cause category that has no supported runbook."}
    if not isinstance(confidence, (int, float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        return {"error": "The AI confidence was outside the supported range."}
    if category == "unknown" and confidence == 0 and refs == []:
        return {"unknown": True, "possible_cause": UNKNOWN_CAUSE, "category": "unknown", "confidence": 0.0}
    if not isinstance(refs, list) or not refs or any(
        not isinstance(ref, str) or ref not in bundle for ref in refs
    ):
        return {"error": "The AI cause did not cite evidence returned by investigation tools."}

    evidence = []
    for tool in dict.fromkeys(refs):
        evidence.extend(f"{tool}: {fact}" for fact in _tool_evidence(tool, bundle[tool]))
    if not evidence:
        return {"error": "The cited tools did not return verifiable evidence."}
    summary = result.get("summary")
    return {
        "possible_cause": cause.strip(),
        "category": category,
        "confidence": round(float(confidence), 3),
        "summary": summary.strip() if isinstance(summary, str) and summary.strip() else cause.strip(),
        "evidence": evidence,
    }


# Heuristic prior confidence per hypothesis category (how specific/diagnostic the pattern is).
# The reported confidence is this prior adjusted by how severe the driving evidence is, so two
# incidents of the same type no longer always show the exact same number.
CATEGORY_PRIORS: dict[str, float] = {
    "availability": 0.90,
    "cooling_failure": 0.90,
    "fan_failure": 0.88,
    "fan_failure_developing": 0.80,
    "thermal_hotspot": 0.70,
    "disk_failing": 0.87,
    "cascading_db_slowdown": 0.87,
    "cascading_saturation": 0.88,
    "cpu_saturation": 0.85,
    "cpu_saturation_unattributed": 0.72,
    "host_vm_contention": 0.80,
    "memory_pressure": 0.84,
    "memory_pressure_unattributed": 0.70,
    "disk_pressure": 0.82,
    "network_congestion": 0.78,
    "multivariate_anomaly": 0.68,
    "healthy": 0.95,
}
SEVERITY_SPAN = 0.08  # max total movement around the prior (+/- 0.04)


def _severity(value: Any, warn: float, crit: float) -> float:
    """0 at the warning level, 1 at/above critical (0.5 when the value is unknown)."""
    if value is None:
        return 0.5
    if crit <= warn:
        return 1.0 if float(value) >= crit else 0.0
    return max(0.0, min(1.0, (float(value) - warn) / (crit - warn)))


def _hyp(cause: str, category: str, prior_key: str, evidence: list[str], severity: float = 0.5) -> dict[str, Any]:
    prior = CATEGORY_PRIORS[prior_key]
    confidence = round(max(0.05, min(0.99, prior + SEVERITY_SPAN * (severity - 0.5))), 3)
    return {"cause": cause, "category": category, "confidence": confidence, "evidence": evidence,
            "confidence_basis": {"prior": prior, "evidence_severity": round(severity, 3)}}


def _score_hypotheses(
    latest: dict[str, Any], health: dict[str, Any], anom: dict[str, Any], corr: dict[str, Any],
    rack: dict[str, Any], deps: dict[str, Any], thresholds: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    hyps: list[dict[str, Any]] = []
    # Use the machine's effective thresholds (defaults + per-machine overrides), not fixed numbers
    eff = thresholds or resolve_machine_thresholds(None)
    cpu_w, cpu_c, _ = eff["metrics"]["cpu_percent"]
    ram_w, ram_c, _ = eff["metrics"]["ram_percent"]
    disk_w, disk_c, _ = eff["metrics"]["disk_percent"]
    temp_w, temp_c = eff["sensors"]["temperature_c"][:2]
    io_w, io_c = eff["sensors"]["disk_io_errors"][:2]
    z = anom.get("z_scores", {})
    cpu, ram, disk = latest.get("cpu_percent"), latest.get("ram_percent"), latest.get("disk_percent")
    temp, fan, io_err = latest.get("temperature_c"), latest.get("fan_rpm"), latest.get("disk_io_errors")
    top_cpu = latest.get("top_cpu_processes") or []
    top_mem = latest.get("top_mem_processes") or []
    peers_hot = rack.get("peers_hot", 0)

    if health.get("status") == "OFFLINE":
        hyps.append(_hyp("Agent heartbeat lost or host network disconnected", "availability", "availability",
                         health.get("reasons", [])))

    # ---- Thermal / cooling -------------------------------------------------------------
    if temp is not None and temp >= temp_w:
        t_sev = _severity(temp, temp_w, temp_c)
        ev = [f"Temperature={temp:.1f}C"]
        if fan is not None:
            ev.append(f"Fan speed={fan:.0f} RPM")
        if cpu is not None:
            ev.append(f"CPU={cpu:.1f}%")
        if rack.get("rack_thermal_event"):
            ev += list(rack.get("notes", []))
            hyps.append(_hyp(
                f"Rack-level cooling failure in {rack['rack']} (CRAC/airflow); "
                f"{peers_hot + 1} machines running hot", "cooling_failure", "cooling_failure", ev, t_sev))
        elif fan is not None and fan < 800:
            ev.append("Fan appears stopped while rack peers are normal")
            hyps.append(_hyp("Fan failure on this server (rack peers unaffected)", "fan_failure", "fan_failure", ev, t_sev))
        elif cpu is not None and cpu >= cpu_w and fan is not None and fan >= 3000:
            pass  # heat is explained by the CPU load; handled by the CPU hypothesis below
        else:
            ev += rack.get("notes", [])
            hyps.append(_hyp("Isolated thermal hotspot (local airflow, heatsink or sensor issue)",
                             "thermal_hotspot", "thermal_hotspot", ev, t_sev))
    elif fan is not None and fan < 800:
        hyps.append(_hyp("Fan failure developing (fan stopped, temperature not yet critical)", "fan_failure", "fan_failure_developing",
                         [f"Fan speed={fan:.0f} RPM", f"Temperature={temp:.1f}C" if temp is not None else "Temperature n/a"],
                         _severity(temp, temp_w - 15, temp_w)))

    # ---- Disk hardware -------------------------------------------------------------------
    if io_err is not None and io_err >= io_w:
        hyps.append(_hyp("Failing disk: rising I/O error count", "disk_failing", "disk_failing",
                         [f"Disk I/O errors={io_err}"] + ([f"CPU={cpu:.1f}% (I/O wait)"] if cpu is not None and cpu >= 50 else []),
                         _severity(io_err, io_w, io_c)))

    # ---- Cascade through dependencies -----------------------------------------------------
    if deps.get("upstream_root_candidates") and cpu is not None and (cpu >= 60 or anom.get("is_anomaly")):
        roots = ", ".join(deps["upstream_root_candidates"])
        hyps.append(_hyp(f"Degraded upstream dependency ({roots}) is slowing this service",
                         "cascading_db_slowdown", "cascading_db_slowdown", list(deps.get("notes", [])) + [f"CPU={cpu:.1f}%"],
                         _severity(cpu, cpu_w, cpu_c)))
    elif len(deps.get("downstream_alerting", [])) >= 2 and cpu is not None and cpu >= cpu_w:
        lead = top_cpu[0]["name"] if top_cpu else "this service"
        hyps.append(_hyp(f"Upstream saturation ('{lead}') cascading to {len(deps['downstream_alerting'])} dependent services",
                         "cascading_db_slowdown", "cascading_saturation", [f"CPU={cpu:.1f}%"] + list(deps.get("notes", [])),
                         _severity(cpu, cpu_w, cpu_c)))

    # ---- Resource saturation ---------------------------------------------------------------
    if cpu is not None and (cpu >= cpu_w or z.get("cpu_percent", 0) >= 2.5):
        lead = top_cpu[0] if top_cpu else None
        ev = [f"CPU={cpu:.1f}%"]
        if lead:
            ev.append(f"Top CPU process: {lead['name']} (pid {lead['pid']}, {lead['cpu_percent']:.1f}%)")
        if corr.get("shared_host_contention"):
            ev.append("Co-located host/VM CPU contention detected")
        if temp is not None and temp >= temp_w and not rack.get("rack_thermal_event"):
            ev.append(f"Temperature {temp:.1f}C is consistent with load; rack peers are normal")
        hyps.append(_hyp(
            f"CPU saturation driven by '{lead['name']}'" if lead else "Elevated CPU workload or host-VM contention",
            "cpu_saturation", "cpu_saturation" if lead else "cpu_saturation_unattributed", ev,
            _severity(cpu, cpu_w, cpu_c)))

    if corr.get("shared_host_contention") and cpu is not None and cpu >= cpu_w:
        lead = top_cpu[0] if top_cpu else None
        hyps.append(_hyp(
            "Host/VM resource contention on shared physical hardware"
            + (f" (heaviest process '{lead['name']}')" if lead else ""),
            "host_vm_contention", "host_vm_contention", list(corr.get("notes", [])), _severity(cpu, cpu_w, cpu_c)))

    if ram is not None and (ram >= ram_w or z.get("ram_percent", 0) >= 2.5):
        lead = top_mem[0] if top_mem else None
        ev = [f"RAM={ram:.1f}%"]
        if lead:
            ev.append(f"Top memory process: {lead['name']} (pid {lead['pid']}, {lead['memory_percent']:.1f}%)")
        hyps.append(_hyp(
            f"Memory pressure / leak in '{lead['name']}'" if lead else "Sustained memory pressure approaching capacity",
            "memory_pressure", "memory_pressure" if lead else "memory_pressure_unattributed", ev,
            _severity(ram, ram_w, ram_c)))

    if disk is not None and (disk >= disk_w or z.get("disk_percent", 0) >= 2.5):
        hyps.append(_hyp("Disk space exhaustion (log accumulation or cache growth)", "disk_pressure", "disk_pressure",
                         [f"Disk={disk:.1f}%"], _severity(disk, disk_w, disk_c)))

    # Traffic surges are a symptom (not the cause) when an upstream dependency is already degraded
    if (max(z.get("net_sent_per_sec", 0), z.get("net_recv_per_sec", 0)) >= 4.0 and cpu is not None and cpu >= 60
            and not deps.get("upstream_root_candidates")):
        hyps.append(_hyp("Network traffic surge driving CPU load", "network_congestion", "network_congestion",
                         ["Network throughput far above baseline", f"CPU={cpu:.1f}%"],
                         _severity(max(z.get("net_sent_per_sec", 0), z.get("net_recv_per_sec", 0)), 4.0, 8.0)))

    if not hyps and anom.get("is_anomaly"):
        contribs = list(anom.get("feature_contributions", {}).items())[:2]
        hyps.append(_hyp("Multivariate deviation from per-machine baseline", "multivariate_anomaly", "multivariate_anomaly",
                         anom.get("reasons", []) + [f"driver={k} ({v:.0%})" for k, v in contribs],
                         max(0.0, min(1.0, float(anom.get("anomaly_score") or 0.5)))))

    if not hyps:
        hyps.append(_hyp("No active fault detected; machine operating within baseline", "healthy", "healthy",
                         health.get("reasons", ["Metrics normal"])))
    return hyps


def _apply_history_prior(hyps: list[dict[str, Any]], similar: dict[str, Any]) -> None:
    """Shift confidence toward categories that explain the most-similar past incidents."""
    votes = similar.get("category_votes", {})
    matches = similar.get("matches", [])
    if not votes or not matches:
        return
    n = len(matches)
    reliability = max(0.0, min(1.0, matches[0]["similarity"]))  # weak matches carry little weight
    for h in hyps:
        if h["category"] == "healthy":
            continue
        cat = HISTORY_ALIAS.get(h["category"], h["category"])
        share = votes.get(cat, 0.0)
        best = next((m for m in matches if m["category"] == cat), None)
        if share > 0 and best:
            h["confidence"] = round(min(0.97, h["confidence"] + 0.08 * share * reliability), 3)
            h["evidence"].append(
                f"History: {share:.0%} similarity-weighted share of the {n} most similar past incidents were '{cat}' "
                f"(best match {best['incident_id']}, similarity {best['similarity']:.2f})"
            )
        else:
            if reliability >= 0.8:  # only discount when the history match is strong
                h["confidence"] = round(max(0.3, h["confidence"] - 0.03), 3)
            h["evidence"].append(f"History: none of the {n} most similar past incidents were '{cat}'")


def run_root_cause_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    mon = state.get("monitoring_report", {})
    trace = list(state.get("reasoning_trace", []))
    if not mon.get("found"):
        return {"root_cause_report": {"hypotheses": []}, "reasoning_trace": trace}

    latest = mon.get("latest_metric") or {}
    health = mon.get("health", {})
    memory = ctx.get("memory") or IncidentMemory.default()

    history = list(mon.get("history") or [])
    if history and history[-1].get("timestamp") == latest.get("timestamp"):
        history = history[:-1]
    baseline = compute_machine_baseline(history)
    baseline_eval = score_against_baseline(latest, baseline)
    anomaly_reasons = (
        [
            f"{item['feature']} differs from its recent baseline (z={item['z_score']:+.1f})."
            for item in baseline_eval["deviating_features"][:3]
        ]
        if baseline_eval["baseline_ready"]
        else []
    )
    anom = {
        **baseline_eval,
        "is_anomaly": health.get("status") in ("WARNING", "CRITICAL")
        or (baseline_eval["baseline_ready"] and baseline_eval["max_abs_z"] >= 3.5),
        "reasons": anomaly_reasons,
        "feature_contributions": {},
    }
    tctx = {**ctx, "memory": memory, "machine_id": mon["machine_id"], "anomaly": anom}
    snapshot = {
        "found": True,
        "machine": {
            "hostname": mon["hostname"],
            "rack": mon.get("rack"),
            "depends_on": mon.get("depends_on", []),
        },
        "health": health,
        "latest": latest,
        "history": history,
        "open_alerts": mon.get("open_alerts", []),
        "host_machine_id": mon.get("host_machine_id"),
        "guest_machines": mon.get("guest_machines", []),
    }
    seed = {"get_machine_snapshot": snapshot}
    brief = (
        f"Investigate server {mon['hostname']} ({mon['data_source']}); "
        f"health={health.get('status')}. "
        f"Latest: cpu={latest.get('cpu_percent')}, ram={latest.get('ram_percent')}, disk={latest.get('disk_percent')}, "
        f"temperature_c={latest.get('temperature_c')}, fan_rpm={latest.get('fan_rpm')}, disk_io_errors={latest.get('disk_io_errors')}. "
        f"Anomaly={anom.get('is_anomaly')}. Open alerts: {[a['title'] for a in mon.get('open_alerts', [])]}."
    )
    ev = gather_evidence(tctx, brief, seed)
    bundle = ev["bundle"]
    rack = bundle.get("get_rack_status") or {}
    deps = bundle.get("get_dependency_impact") or {}
    corr = bundle.get("get_cross_machine_correlations") or {}
    similar = bundle.get("find_similar_incidents") or {}
    analysis_method = ev["planner"]
    analysis_error = None
    hypotheses: list[dict[str, Any]] = []
    primary_cause = UNKNOWN_CAUSE
    primary_category = "unknown"
    confidence = 0.0
    narrative = None
    evidence: list[str] = []

    if analysis_method == "llm_tool_calling":
        parsed = _parse_llm_analysis(ev["llm_text"] or "", bundle, memory)
        if "error" in parsed:
            analysis_error = parsed["error"]
        elif not parsed.get("unknown"):
            primary_cause = parsed["possible_cause"]
            primary_category = parsed["category"]
            confidence = parsed["confidence"]
            narrative = parsed["summary"]
            evidence = parsed["evidence"]
            hypotheses = [{
                "cause": primary_cause,
                "category": primary_category,
                "confidence": confidence,
                "evidence": evidence,
            }]
    else:
        hypotheses = _score_hypotheses(latest, health, anom, corr, rack, deps,
                                       resolve_machine_thresholds({"thresholds": mon.get("thresholds")}))
        _apply_history_prior(hypotheses, similar)
        hypotheses.sort(key=lambda item: item["confidence"], reverse=True)
        primary = hypotheses[0]
        primary_cause = primary["cause"]
        primary_category = primary["category"]
        confidence = primary["confidence"]
        evidence = list(primary["evidence"])

    rb_cat = RUNBOOK_ALIAS.get(primary_category, primary_category)
    runbook = bundle.get("lookup_runbook")
    if analysis_method == "deterministic_fallback" and not runbook:
        runbook = execute_tool("lookup_runbook", {"category": rb_cat}, tctx, bundle)
        ev["tool_calls"].append({
            "tool": "lookup_runbook",
            "args": {"category": rb_cat},
            "planner": "deterministic_fallback",
            "ok": bool(runbook.get("found")),
            "result_preview": compact(runbook, 240),
        })

    symptoms = build_symptoms(latest, anom, rack, deps, corr)
    report = {
        "primary_cause": primary_cause,
        "primary_category": primary_category,
        "confidence": confidence,
        "hypotheses": hypotheses,
        "llm_narrative": narrative,
        "planner": ev["planner"],
        "analysis_method": analysis_method,
        "analysis_error": analysis_error or ev.get("fallback_reason"),
        "evidence": evidence,
        "anomaly_summary": anom,
        "tool_calls": ev["tool_calls"],
        "symptoms": symptoms,
        "similar_incidents": similar.get("matches", [])[:3],
        "history_votes": similar.get("category_votes", {}),
        "upstream_roots": deps.get("upstream_root_candidates", []),
        "runbook": runbook if runbook and runbook.get("found") else None,
        "rack_status": rack,
        "dependency_impact": deps,
        "cross_machine_correlations": corr,
    }
    top_match = (similar.get("matches") or [None])[0]
    trace.append(
        {
            "agent": "ai_investigator",
            "status": "completed",
            "summary": (
                f"Possible cause ({confidence:.0%} confidence): {primary_cause}"
                if hypotheses
                else analysis_error or UNKNOWN_CAUSE
            ),
            "evidence": evidence
            + [f"Investigation method: {analysis_method}."]
            + [f"Information checked: {', '.join(c['tool'] for c in ev['tool_calls'])}."]
            + ([f"closest past incident {top_match['incident_id']} ({top_match['category']}, sim {top_match['similarity']:.2f})"]
                if top_match else []),
        }
    )
    return {"root_cause_report": report, "reasoning_trace": trace}
