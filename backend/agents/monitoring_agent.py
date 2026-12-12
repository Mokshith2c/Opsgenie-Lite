"""Monitoring Agent: collects authoritative machine state, health, and active alerts."""
from __future__ import annotations

from typing import Any

from ..tools.ops_tools import get_machine_snapshot


def run_monitoring_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    store = ctx["store"]
    settings = ctx["settings"]
    machine_id = state["machine_id"]

    snap = get_machine_snapshot(store, settings, machine_id)
    if not snap["found"]:
        trace = list(state.get("reasoning_trace", []))
        trace.append(
            {
                "agent": "monitoring",
                "status": "error",
                "summary": f"Machine '{machine_id}' not found in registry.",
                "evidence": [],
            }
        )
        return {
            "error": f"Unknown machine {machine_id}",
            "monitoring_report": {"found": False},
            "reasoning_trace": trace,
        }

    machine = snap["machine"]
    health = snap["health"]
    latest = snap["latest"] or {}
    open_alerts = snap["open_alerts"]

    evidence = [
        f"data_source={machine['data_source']}, platform={machine['platform']}",
        f"health_status={health['status']} (score={health['score']})",
        f"temperature={health['temperature']}",
        f"open_alerts={len(open_alerts)}, history_samples={len(snap['history'])}",
    ]
    if snap["host_machine_id"]:
        evidence.append(f"shares_resources_with={snap['host_machine_id']}")
    if snap["guest_machines"]:
        evidence.append(f"hosts_virtual_guests={len(snap['guest_machines'])}")

    report = {
        "found": True,
        "machine_id": machine_id,
        "hostname": machine["hostname"],
        "data_source": machine["data_source"],
        "platform": machine["platform"],
        "rack": machine.get("rack"),
        "depends_on": machine.get("depends_on", []),
        "thresholds": machine.get("thresholds"),
        "health": health,
        "latest_metric": latest,
        "open_alerts": open_alerts,
        "host_machine_id": snap["host_machine_id"],
        "guest_machines": snap["guest_machines"],
        "history": snap["history"],
    }
    trace = list(state.get("reasoning_trace", []))
    trace.append(
        {
            "agent": "monitoring",
            "status": "completed",
            "summary": (
                f"Collected snapshot for {machine['hostname']} ({machine['data_source']}): "
                f"status={health['status']}, open_alerts={len(open_alerts)}."
            ),
            "evidence": evidence,
        }
    )
    return {"monitoring_report": report, "reasoning_trace": trace}
