"""Correlation Agent: cross-machine contention, shared-host effects, rack (cooling) and
service-dependency (cascade) correlation."""
from __future__ import annotations

from typing import Any

from ..tools.ops_tools import (
    compute_cross_machine_correlations,
    get_dependency_impact,
    get_rack_status,
)


def run_correlation_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    mon = state.get("monitoring_report", {})
    trace = list(state.get("reasoning_trace", []))
    if not mon.get("found"):
        return {"correlation_report": {"skipped": True}, "reasoning_trace": trace}

    store = ctx["store"]
    corr = compute_cross_machine_correlations(store, mon["machine_id"])
    rack = get_rack_status(store, mon["machine_id"])
    deps = get_dependency_impact(store, mon["machine_id"])
    corr["rack_status"] = rack
    corr["dependency_impact"] = deps

    peers = corr["correlated_machines"]
    evidence = list(corr["notes"]) + list(rack["notes"]) + list(deps["notes"])
    for p in peers[:3]:
        evidence.append(
            f"peer={p['hostname']} ({p['relationship']}, cpu_r={p['cpu_correlation']}, alerts={p['active_alert_count']})"
        )

    trace.append(
        {
            "agent": "correlation",
            "status": "completed",
            "summary": (
                f"Evaluated fleet correlations: {len(peers)} correlated peer(s), "
                f"shared_host_contention={corr['shared_host_contention']}, "
                f"rack_thermal_event={rack['rack_thermal_event']}, "
                f"upstream_degraded={len(deps['upstream_root_candidates'])}, "
                f"downstream_affected={len(deps['downstream_alerting'])}."
            ),
            "evidence": evidence,
        }
    )
    return {"correlation_report": corr, "reasoning_trace": trace}
