"""Incident Commander Agent: compiles final explainable incident record and verdict."""
from __future__ import annotations

from typing import Any


def run_commander_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    mon = state.get("monitoring_report", {})
    anom = state.get("anomaly_report", {})
    corr = state.get("correlation_report", {})
    rc = state.get("root_cause_report", {})
    rem = state.get("remediation_plan", {})
    trace = list(state.get("reasoning_trace", []))

    if not mon.get("found"):
        return {
            "commander_summary": {
                "incident_status": "ERROR",
                "severity": "INFO",
                "executive_summary": state.get("error", "Machine not found"),
            },
            "reasoning_trace": trace,
        }

    health_status = mon["health"]["status"]
    open_alerts = mon.get("open_alerts", [])
    is_anom = bool(anom.get("is_anomaly"))

    if health_status == "CRITICAL" or any(a["severity"] == "CRITICAL" for a in open_alerts):
        severity = "CRITICAL"
    elif health_status in ("WARNING", "OFFLINE") or is_anom or open_alerts:
        severity = "WARNING"
    else:
        severity = "INFO"

    incident_status = "NO_INCIDENT" if severity == "INFO" and not is_anom else "OPEN"
    safety_mode = rem.get("safety_decision", {}).get("execution_mode", "DRY_RUN_ONLY")

    exec_summary = (
        f"[{mon['data_source']}] {mon['hostname']}: {severity} ({incident_status}). "
        f"Root cause: {rc.get('primary_cause', 'N/A')}. "
        f"Recommended action: {rem.get('recommended_action', 'inspect_only')} ({safety_mode})."
    )
    plan_chain = " -> ".join(st["action_id"] for st in rem.get("steps", []))
    if len(rem.get("steps", [])) > 1:
        exec_summary += f" Action plan: {plan_chain}."
    if corr.get("shared_host_contention"):
        exec_summary += " Shared physical host/VM contention noted."

    trace.append(
        {
            "agent": "commander",
            "status": "completed",
            "summary": exec_summary,
            "evidence": [
                f"severity={severity}",
                f"incident_status={incident_status}",
                f"agents_executed={len(trace) + 1}",
            ],
        }
    )
    return {
        "commander_summary": {
            "incident_status": incident_status,
            "severity": severity,
            "executive_summary": exec_summary,
            "recommended_action": rem.get("recommended_action", "inspect_only"),
            "safety_execution_mode": safety_mode,
        },
        "reasoning_trace": trace,
    }
