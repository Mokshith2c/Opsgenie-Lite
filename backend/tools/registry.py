"""Tool registry exposed to the Root Cause agent (LLM tool-calling or deterministic planner).

All tools are READ-ONLY. The LLM can choose which to call, but it can never mutate
infrastructure: remediation goes through the Safety Engine only.
Machine IDs are always pinned to the incident's target machine.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from .ops_tools import (
    build_symptoms,
    compute_cross_machine_correlations,
    get_dependency_impact,
    get_machine_snapshot,
    get_rack_status,
)

_MACHINE_PARAM = {
    "type": "object",
    "properties": {"machine_id": {"type": "string", "description": "Target machine (always the incident machine)."}},
    "required": [],
}

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "get_machine_snapshot",
        "description": "Current health, latest metrics (CPU, RAM, disk, temperature, fan RPM, disk I/O errors) and open alerts for the machine.",
        "parameters": _MACHINE_PARAM,
    },
    {
        "name": "get_rack_status",
        "description": "Simulator-only / hardware-sensor tool: temperature/fan state of every machine in the same rack. Real Windows/VM agents typically do not report rack, temperature_c, or fan_rpm sensors.",
        "parameters": _MACHINE_PARAM,
    },
    {
        "name": "get_dependency_impact",
        "description": "Upstream dependencies that are alerting and downstream services affected. Use to detect cascading failures.",
        "parameters": _MACHINE_PARAM,
    },
    {
        "name": "get_cross_machine_correlations",
        "description": "Peer machines whose CPU/RAM correlate with this one, plus shared physical-host contention.",
        "parameters": _MACHINE_PARAM,
    },
    {
        "name": "find_similar_incidents",
        "description": "Search historical and previously resolved incidents with a similar symptom signature; returns root causes, actions taken and outcomes.",
        "parameters": _MACHINE_PARAM,
    },
    {
        "name": "lookup_runbook",
        "description": "Fetch the runbook (checks, actions, escalation) for a root-cause category, e.g. cooling_failure, fan_failure, disk_failing, cpu_saturation, memory_leak, disk_pressure, network_congestion, cascading_db_slowdown, host_vm_contention.",
        "parameters": {
            "type": "object",
            "properties": {"category": {"type": "string"}},
            "required": ["category"],
        },
    },
]
TOOL_NAMES = {t["name"] for t in TOOL_SPECS}


def openai_tool_schemas() -> list[dict[str, Any]]:
    return [{"type": "function", "function": t} for t in TOOL_SPECS]


def _slim_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    if not snap.get("found"):
        return snap
    m = snap["machine"]
    return {
        "found": True,
        "hostname": m["hostname"],
        "rack": m.get("rack"),
        "depends_on": m.get("depends_on", []),
        "health": snap["health"],
        "latest": {k: v for k, v in (snap["latest"] or {}).items()
                   if k in ("cpu_percent", "ram_percent", "disk_percent", "temperature_c", "fan_rpm",
                            "disk_io_errors", "load_avg_1m", "top_cpu_processes")},
        "open_alerts": [{"title": a["title"], "severity": a["severity"]} for a in snap["open_alerts"]],
    }


def _symptoms_for(ctx: dict[str, Any], machine_id: str, bundle: dict[str, Any]) -> dict[str, Any]:
    snap = bundle.get("get_machine_snapshot") or {}
    latest = snap.get("latest") or {}
    rack = bundle.get("get_rack_status") or {}
    deps = bundle.get("get_dependency_impact") or {}
    corr = bundle.get("get_cross_machine_correlations") or {}
    return build_symptoms(latest, ctx.get("anomaly") or {}, rack, deps, corr)


def execute_tool(name: str, args: dict[str, Any], ctx: dict[str, Any], bundle: dict[str, Any]) -> dict[str, Any]:
    """Run an allow-listed read-only tool. `ctx['machine_id']` pins the target machine."""
    if name not in TOOL_NAMES:
        return {"error": f"Unknown tool '{name}'. Allowed: {sorted(TOOL_NAMES)}"}
    store = ctx["store"]
    mid = ctx["machine_id"]
    try:
        if name == "get_machine_snapshot":
            return _slim_snapshot(get_machine_snapshot(store, ctx["settings"], mid))
        if name == "get_rack_status":
            return get_rack_status(store, mid)
        if name == "get_dependency_impact":
            return get_dependency_impact(store, mid)
        if name == "get_cross_machine_correlations":
            return compute_cross_machine_correlations(store, mid)
        if name == "find_similar_incidents":
            from ..services.incident_memory import live_incidents_from_store
            symptoms = _symptoms_for(ctx, mid, bundle)
            res = ctx["memory"].find_similar(symptoms, k=5, extra=live_incidents_from_store(store))
            res["symptoms"] = symptoms
            return res
        if name == "lookup_runbook":
            cat = str(args.get("category", ""))
            return ctx["memory"].get_runbook(cat)
    except Exception as exc:  # tools never crash the investigation
        return {"error": f"{type(exc).__name__}: {exc}"}
    return {"error": "unreachable"}


def compact(result: Any, limit: int = 3500) -> str:
    text = json.dumps(result, default=str)
    return text if len(text) <= limit else text[:limit] + "...[truncated]"


ToolFn = Callable[..., dict[str, Any]]
