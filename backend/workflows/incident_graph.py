"""Single-agent incident investigation and incident-record persistence."""
from __future__ import annotations

from typing import Any, Optional

from ..agents.monitoring_agent import run_monitoring_agent
from ..agents.remediation_agent import run_remediation_agent
from ..agents.root_cause_agent import run_root_cause_agent
from ..database.store import new_id, utcnow


def _correlation_summary(report: dict[str, Any]) -> dict[str, Any]:
    rack = report.get("rack_status") or {}
    dependencies = report.get("dependency_impact") or {}
    correlations = report.get("cross_machine_correlations") or {}
    return {
        "shared_host_contention": correlations.get("shared_host_contention", False),
        "correlated_machines": correlations.get("correlated_machines", []),
        "notes": list(correlations.get("notes", []))
        + list(rack.get("notes", []))
        + list(dependencies.get("notes", [])),
        "rack_status": {
            "rack": rack.get("rack"),
            "peers_hot": rack.get("peers_hot", 0),
            "peers_total": rack.get("peers_total", 0),
            "rack_thermal_event": rack.get("rack_thermal_event", False),
        },
        "dependency_impact": dependencies,
    }


def _runbook_with_server_checks(runbook: Any, plan: dict[str, Any]) -> Any:
    """Put checks derived from this server's own data ahead of the generic runbook checks."""
    extra = plan.get("evidence_checks") or []
    if not runbook or not extra:
        return runbook
    merged = dict(runbook)
    merged["checks"] = list(extra) + [c for c in runbook.get("checks", []) if c not in extra]
    merged["server_specific_checks"] = len(extra)
    return merged


def run_incident_investigation(
    store: Any,
    settings: Any,
    detector: Any,
    safety: Any,
    machine_id: str,
    trigger_alert_id: Optional[str] = None,
    human_approved: bool = False,
    memory: Optional[Any] = None,
    llm_factory: Optional[Any] = None,
    progress: Optional[Any] = None,
) -> dict[str, Any]:
    """Gather a server snapshot, let one investigator select tools, then save its result."""
    from ..services.incident_memory import IncidentMemory

    ctx = {
        "store": store,
        "settings": settings,
        "detector": detector,
        "safety": safety,
        "memory": memory or IncidentMemory.default(),
        "llm_factory": llm_factory,
        "progress": progress,
    }

    def emit(stage: str, status: str, detail: str = "") -> None:
        if progress:
            try:
                progress({"stage": stage, "status": status, "detail": detail})
            except Exception:  # progress reporting must never break an investigation
                pass
    state: dict[str, Any] = {
        "machine_id": machine_id,
        "trigger_alert_id": trigger_alert_id,
        "human_approved": human_approved,
        "reasoning_trace": [],
    }
    emit("snapshot", "running", "Reading current metrics, alerts and history")
    state.update(run_monitoring_agent(state, ctx))
    mon = state.get("monitoring_report", {})
    if not mon.get("found"):
        emit("snapshot", "failed", "Server not found")
        raise ValueError(f"Unknown machine {machine_id}")
    emit("snapshot", "done", f"{len(mon.get('open_alerts', []))} open alert(s), "
                             f"{len(mon.get('history') or [])} recent readings")

    emit("evidence", "running", "Collecting evidence")
    state.update(run_root_cause_agent(state, ctx))
    root = state.get("root_cause_report", {})
    emit("evidence", "done", f"{len(root.get('tool_calls', []))} check(s) run "
                             f"({root.get('analysis_method', 'unknown')})")
    emit("root_cause", "done", root.get("primary_cause", "Not assessed"))

    emit("remediation", "running", "Checking safe next steps")
    state.update(run_remediation_agent(state, ctx))
    plan = state.get("remediation_plan", {})
    emit("remediation", "done", plan.get("recommended_action", "inspect_only").replace("_", " "))
    alerts = mon.get("open_alerts", [])
    health_status = (mon.get("health") or {}).get("status")

    if health_status == "CRITICAL" or any(a.get("severity") == "CRITICAL" for a in alerts):
        severity = "CRITICAL"
    elif health_status in ("WARNING", "OFFLINE") or alerts:
        severity = "WARNING"
    else:
        severity = "INFO"
    status = "NO_INCIDENT" if severity == "INFO" and root.get("primary_category") == "healthy" else "OPEN"

    action = plan.get("recommended_action", "inspect_only")
    summary = (
        f"[{mon['data_source']}] {mon['hostname']}: {severity}. "
        f"Possible cause: {root.get('primary_cause', 'Not assessed')}. "
        f"Recommended next step: {action.replace('_', ' ')}."
    )
    trace = list(state.get("reasoning_trace", []))
    trace.append(
        {
            "agent": "investigation_complete",
            "status": "completed",
            "summary": summary,
            "evidence": [
                f"Related active alerts: {len(alerts)}.",
                f"Investigation method: {root.get('analysis_method', 'unknown')}.",
                "Remediation is simulated only and requires operator approval.",
            ],
        }
    )

    now = utcnow()
    incident = {
        "incident_id": new_id("inc"),
        "machine_id": machine_id,
        "hostname": mon["hostname"],
        "data_source": mon["data_source"],
        "trigger_alert_id": trigger_alert_id,
        "related_alerts": alerts,
        "orchestrator": "single_agent",
        "analysis_method": root.get("analysis_method", "deterministic_fallback"),
        "analysis_error": root.get("analysis_error"),
        "status": status,
        "severity": severity,
        "summary": summary,
        "primary_cause": root.get("primary_cause", "Not assessed"),
        "primary_category": root.get("primary_category", "unknown"),
        "symptoms": root.get("symptoms", {}),
        "similar_incidents": root.get("similar_incidents", []),
        "runbook": _runbook_with_server_checks(root.get("runbook"), plan),
        "planner": root.get("planner"),
        "tool_calls": root.get("tool_calls", []),
        "confidence": root.get("confidence", 0.0),
        "hypotheses": root.get("hypotheses", []),
        "llm_narrative": root.get("llm_narrative"),
        "evidence": root.get("evidence", []),
        "anomaly_summary": root.get("anomaly_summary", {}),
        "correlation_summary": _correlation_summary(root),
        "remediation_plan": plan,
        "reasoning_trace": trace,
        "created_at": now,
        "updated_at": now,
    }
    store.create_incident(incident)
    emit("saved", "done", incident["incident_id"])
    if hasattr(store, "record_simulator_audit") and status != "NO_INCIDENT":
        safety_dec = plan.get("safety_decision") or {}
        is_blocked = safety_dec.get("execution_mode") == "BLOCKED"
        store.record_simulator_audit(
            {
                "ts": now,
                "incident_id": incident["incident_id"],
                "machine_id": machine_id,
                "data_source": mon["data_source"],
                "proposed_action": action,
                "decision": "BLOCKED" if is_blocked else "PROPOSED",
                "execution_status": "BLOCKED" if is_blocked else "PENDING_APPROVAL",
                "safety_execution_mode": safety_dec.get("execution_mode"),
                "actor": "remediation-agent",
                "reason": safety_dec.get("reason", ""),
            }
        )
    store.audit_log(
        "incident-investigator",
        "incident_investigated",
        {
            "incident_id": incident["incident_id"],
            "machine_id": machine_id,
            "severity": severity,
            "analysis_method": incident["analysis_method"],
        },
    )
    return incident
