"""Remediation Agent: builds a multi-step, reversible action plan; every step is gated by the Safety Engine."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..security.safety import ACTION_CATALOG
from ..services.health import resolve_machine_thresholds

# Heuristics for memory incidents (documented here, not buried in the logic)
MIN_TREND_SAMPLES = 12            # readings needed before a trend is trusted
MIN_TREND_SPAN_MINUTES = 5.0      # ... spread over at least this long
LEAK_GROWTH_PP_PER_HOUR = 2.0     # RAM rising at least this fast (percentage points/hour) looks like a leak
LEAD_PROCESS_MIN_PERCENT = 10.0   # a single process must hold this much memory to be the restart target

# Ordered playbook per root-cause category (inspect first, then mitigate, then escalate).
PLAYBOOK: dict[str, list[str]] = {
    "cooling_failure": ["inspect_rack_cooling", "migrate_workload", "raise_alert"],
    "thermal_hotspot": ["inspect_rack_cooling", "migrate_workload", "raise_alert"],
    "fan_failure": ["migrate_workload", "open_hardware_ticket", "raise_alert"],
    "disk_failing": ["migrate_workload", "open_hardware_ticket", "raise_alert"],
    "cpu_saturation": ["throttle_batch_job"],
    "host_vm_contention": ["throttle_batch_job"],
    "memory_pressure": ["restart_noncritical_service"],
    "memory_leak": ["restart_noncritical_service"],
    "disk_pressure": ["rotate_logs"],
    "network_congestion": ["throttle_batch_job"],
    "cascading_db_slowdown": ["throttle_batch_job", "raise_alert"],
    "multivariate_anomaly": ["clear_temp_cache"],
    "availability": ["inspect_only", "raise_alert"],
    "healthy": ["inspect_only"],
}


def _as_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def _ram_trend_pp_per_hour(history: list[dict[str, Any]]) -> tuple[float | None, float]:
    """Least-squares slope of RAM% over time (percentage points per hour) and the span in minutes."""
    pts = []
    for row in history:
        t, v = _as_time(row.get("timestamp")), row.get("ram_percent")
        if t is not None and v is not None:
            pts.append((t.timestamp(), float(v)))
    if len(pts) < MIN_TREND_SAMPLES:
        return None, 0.0
    pts.sort()
    span_min = (pts[-1][0] - pts[0][0]) / 60.0
    if span_min < MIN_TREND_SPAN_MINUTES:
        return None, span_min
    n = len(pts)
    mean_t = sum(t for t, _ in pts) / n
    mean_v = sum(v for _, v in pts) / n
    denom = sum((t - mean_t) ** 2 for t, _ in pts)
    if denom == 0:
        return None, span_min
    slope_per_sec = sum((t - mean_t) * (v - mean_v) for t, v in pts) / denom
    return slope_per_sec * 3600.0, span_min


def _memory_plan(mon: dict[str, Any]) -> dict[str, Any]:
    """Build a memory-incident plan from this server's own evidence instead of a fixed script."""
    latest = mon.get("latest_metric") or {}
    ram = latest.get("ram_percent")
    eff = resolve_machine_thresholds({"thresholds": mon.get("thresholds")})
    ram_warn, ram_crit, _ = eff["metrics"]["ram_percent"]
    procs = [p for p in (latest.get("top_mem_processes") or []) if p.get("name")]
    lead = procs[0] if procs else None
    lead_pct = float(lead.get("memory_percent") or 0.0) if lead else 0.0
    growth, span_min = _ram_trend_pp_per_hour(list(mon.get("history") or []))
    leak_like = growth is not None and growth >= LEAK_GROWTH_PP_PER_HOUR
    critical = ram is not None and ram >= ram_crit
    has_target = lead is not None and lead_pct >= LEAD_PROCESS_MIN_PERCENT

    if procs:
        top3 = ", ".join(f"{p['name']} ({float(p.get('memory_percent') or 0):.1f}%)" for p in procs[:3])
        inspect_desc = f"Read-only: review the biggest memory users on this server: {top3}."
    else:
        inspect_desc = "Read-only: review memory use on this server (no per-process data was reported)."

    overrides: dict[str, dict[str, str]] = {
        "inspect_only": {
            "description": inspect_desc,
            "reason": "Always first: confirm what is using memory before changing anything.",
        }
    }
    actions = ["inspect_only"]

    trend_txt = (
        f"RAM is rising about {growth:.1f} points/hour" if leak_like
        else f"RAM is steady ({growth:+.1f} points/hour)" if growth is not None
        else "not enough history yet to judge a trend"
    )
    if (leak_like and has_target) or (critical and has_target):
        actions.append("restart_noncritical_service")
        overrides["restart_noncritical_service"] = {
            "description": f"Simulate restarting '{lead['name']}' (using {lead_pct:.1f}% of memory); no real service is changed.",
            "reason": (f"{trend_txt}, and '{lead['name']}' is the largest consumer."
                       if leak_like else
                       f"RAM is critical ({ram:.1f}% of {ram_crit:g}% limit) and '{lead['name']}' is the largest consumer."),
        }
    else:
        actions.append("clear_temp_cache")
        why = ("no single process dominates memory" if not has_target else "no sign of a leak")
        overrides["clear_temp_cache"] = {
            "description": "Simulate clearing temporary files and caches to free memory.",
            "reason": f"Lower-risk first step: {trend_txt}; {why}. Restart a service only if memory keeps climbing.",
        }

    eta_min = None
    if leak_like and ram is not None and growth and ram < ram_crit:
        eta_min = (ram_crit - ram) / growth * 60.0
    if leak_like or critical:
        actions.append("raise_alert")
        overrides["raise_alert"] = {
            "description": "Notify the owning team with this evidence attached.",
            "reason": (f"At this rate RAM reaches the critical level in about {eta_min:.0f} minutes."
                       if eta_min is not None else "RAM is already at the critical level."),
        }

    checks: list[str] = []
    if lead:
        checks.append(f"Check '{lead['name']}' (pid {lead.get('pid', '?')}): it holds {lead_pct:.1f}% of memory, the most on this server.")
    checks.append(f"RAM trend: {trend_txt}" + (f" (measured over {span_min:.0f} min)." if growth is not None else "."))
    if eta_min is not None:
        checks.append(f"At the current rate RAM reaches the critical limit ({ram_crit:g}%) in about {eta_min:.0f} minutes.")
    if lead:
        checks.append(f"Find out whether '{lead['name']}' was recently updated, restarted or given a new workload.")

    return {
        "actions": actions,
        "overrides": overrides,
        "checks": checks,
        "analysis": {
            "ram_percent": ram,
            "ram_warn": ram_warn,
            "ram_crit": ram_crit,
            "growth_pp_per_hour": None if growth is None else round(growth, 2),
            "trend_window_minutes": round(span_min, 1),
            "leak_like": leak_like,
            "lead_process": None if not lead else {"name": lead["name"], "pid": lead.get("pid"), "memory_percent": lead_pct},
            "minutes_to_critical": None if eta_min is None else round(eta_min, 1),
        },
    }


def _step(action_id: str, machine: dict[str, Any], ctx: dict[str, Any], approved: bool,
          override: dict[str, str] | None = None) -> dict[str, Any]:
    meta = ACTION_CATALOG[action_id]
    decision = ctx["safety"].evaluate(ctx["settings"], ctx["store"], machine, action_id, human_approved=approved)
    override = override or {}
    return {
        "action_id": action_id,
        "description": override.get("description", meta["description"]),
        **({"reason": override["reason"]} if override.get("reason") else {}),
        "risk": meta["risk"],
        "reversible": meta["reversible"],
        "rollback": meta["rollback"],
        "safety_decision": decision.to_dict(),
    }


def run_remediation_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    mon = state.get("monitoring_report", {})
    rc = state.get("root_cause_report", {})
    trace = list(state.get("reasoning_trace", []))
    if not mon.get("found"):
        return {"remediation_plan": {"actions": []}, "reasoning_trace": trace}

    category = rc.get("primary_category", "healthy")
    action_ids = PLAYBOOK.get(category, ["inspect_only"])
    upstream_roots = rc.get("upstream_roots") or []
    cascade_victim = category == "cascading_db_slowdown" and bool(upstream_roots)
    if cascade_victim:
        # Never "fix" a victim: the remedy belongs to the upstream origin that is investigated separately.
        action_ids = ["inspect_only", "raise_alert"]
    dynamic = None
    if category in ("memory_pressure", "memory_leak") and not cascade_victim:
        dynamic = _memory_plan(mon)
        action_ids = dynamic["actions"]
    machine = {"machine_id": mon["machine_id"], "hostname": mon["hostname"], "data_source": mon["data_source"]}
    approved = bool(state.get("human_approved", False))
    overrides = dynamic["overrides"] if dynamic else {}
    steps = [_step(a, machine, ctx, approved, overrides.get(a)) for a in action_ids]

    # Primary executable action = first state-changing step; otherwise the first (read-only) step.
    primary = next((s for s in steps if s["risk"] != "NONE"), steps[0])
    # Which planned actions did similar past incidents actually use?
    same_cat = [m for m in rc.get("similar_incidents", []) if m.get("category") == category]
    history_support = sorted({a for m in same_cat for a in m.get("actions_taken", []) if a in action_ids})

    plan = {
        "recommended_action": primary["action_id"],
        "description": primary["description"],
        "risk": primary["risk"],
        "reversible": primary["reversible"],
        "rollback": primary["rollback"],
        "safety_decision": primary["safety_decision"],
        "steps": steps,
        "history_support": history_support,
        "executed": False,
    }
    if dynamic:
        plan["evidence_checks"] = dynamic["checks"]
        plan["rationale"] = dynamic["analysis"]
        plan["description"] = primary["description"]
    if cascade_victim:
        plan["target_note"] = (
            f"This node is a downstream victim. Remediate the upstream origin ({', '.join(upstream_roots)}) instead."
        )
    chain = " -> ".join(action_ids)
    trace.append(
        {
            "agent": "remediation",
            "status": "completed",
            "summary": (
                f"Plan for '{category}': {chain}. Primary '{primary['action_id']}' (risk={primary['risk']}); "
                f"Safety Engine -> {primary['safety_decision']['execution_mode']}."
            ),
            "evidence": [primary["safety_decision"]["reason"],
                         f"blast_radius_pct={primary['safety_decision']['blast_radius_pct']}%"]
            + ([f"also used in similar past incidents: {', '.join(history_support)}"] if history_support else []),
        }
    )
    return {"remediation_plan": plan, "reasoning_trace": trace}
