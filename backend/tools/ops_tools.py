"""Typed read-only inspection tools used by the incident investigator."""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Optional
import numpy as np

from ..database.store import utcnow
from ..services.health import evaluate_health


def get_machine_snapshot(store: Any, settings: Any, machine_id: str) -> dict[str, Any]:
    """Return machine metadata, health evaluation, latest metric, and recent window."""
    machine = store.get_machine(machine_id)
    if not machine:
        return {"found": False, "machine_id": machine_id}
    latest = store.latest_metric(machine_id)
    status, score, reasons = evaluate_health(
        latest, machine.get("last_seen"), settings.agent_stale_seconds
    )
    history = store.recent_metrics(machine_id, limit=60)
    alerts = store.list_alerts(machine_id=machine_id, limit=25)
    open_alerts = [a for a in alerts if a["status"] in ("OPEN", "ACKNOWLEDGED")]
    host_id = machine.get("host_machine_id")
    guests = [
        {"machine_id": m["machine_id"], "hostname": m["hostname"]}
        for m in store.list_machines()
        if m.get("host_machine_id") == machine_id
    ]
    return {
        "found": True,
        "machine": machine,
        "health": {
            "status": status,
            "score": score,
            "reasons": reasons,
            "temperature": (
                f"{latest['temperature_c']:.1f} C"
                if latest and latest.get("temperature_c") is not None
                else "Sensor unavailable"
            ),
        },
        "latest": latest,
        "history": history,
        "open_alerts": open_alerts,
        "host_machine_id": host_id,
        "guest_machines": guests,
    }


def compute_cross_machine_correlations(
    store: Any,
    target_machine_id: str,
    window_minutes: int = 15,
) -> dict[str, Any]:
    """Compute time-bucketed metric correlations & co-occurring alerts across machines."""
    target = store.get_machine(target_machine_id)
    if not target:
        return {"correlated_machines": [], "shared_host_contention": False, "notes": []}

    since = utcnow() - timedelta(minutes=window_minutes)
    target_rows = store.metric_history(target_machine_id, since, limit=120)
    target_cpu = [float(r["cpu_percent"]) for r in target_rows if r.get("cpu_percent") is not None]
    target_ram = [float(r["ram_percent"]) for r in target_rows if r.get("ram_percent") is not None]

    correlated: list[dict[str, Any]] = []
    shared_host_contention = False
    notes: list[str] = []

    target_host = target.get("host_machine_id")
    for other in store.list_machines():
        oid = other["machine_id"]
        if oid == target_machine_id:
            continue
        # Never conflate REAL and SIMULATED correlations silently; mark data_source explicitly
        other_rows = store.metric_history(oid, since, limit=120)
        other_alerts = [
            a for a in store.list_alerts(machine_id=oid, limit=10)
            if a["status"] in ("OPEN", "ACKNOWLEDGED")
        ]
        is_host_pair = (
            (target_host is not None and oid == target_host)
            or (other.get("host_machine_id") == target_machine_id)
            or (target_host is not None and other.get("host_machine_id") == target_host)
        )

        cpu_corr: Optional[float] = None
        ram_corr: Optional[float] = None
        n_common = min(len(target_cpu), len(other_rows))
        if n_common >= 5:
            t_c = np.asarray(target_cpu[-n_common:], dtype=float)
            o_c = np.asarray([float(r["cpu_percent"]) for r in other_rows[-n_common:]], dtype=float)
            if np.std(t_c) > 0.5 and np.std(o_c) > 0.5:
                cpu_corr = round(float(np.corrcoef(t_c, o_c)[0, 1]), 3)
            t_r = np.asarray(target_ram[-n_common:], dtype=float)
            o_r = np.asarray([float(r["ram_percent"]) for r in other_rows[-n_common:]], dtype=float)
            if np.std(t_r) > 0.5 and np.std(o_r) > 0.5:
                ram_corr = round(float(np.corrcoef(t_r, o_r)[0, 1]), 3)

        if is_host_pair and (other_alerts or (cpu_corr is not None and cpu_corr >= 0.65)):
            shared_host_contention = True
            notes.append(
                f"{other['hostname']} ({oid}) shares physical host hardware with {target['hostname']}"
            )

        if other_alerts or (cpu_corr is not None and abs(cpu_corr) >= 0.65) or is_host_pair:
            correlated.append(
                {
                    "machine_id": oid,
                    "hostname": other["hostname"],
                    "data_source": other["data_source"],
                    "relationship": "shared_physical_host" if is_host_pair else "peer_fleet",
                    "cpu_correlation": cpu_corr,
                    "ram_correlation": ram_corr,
                    "active_alert_count": len(other_alerts),
                    "active_alert_titles": [a["title"] for a in other_alerts[:3]],
                }
            )

    if not notes and not correlated:
        notes.append("No significant cross-machine correlation detected in recent window.")

    return {
        "correlated_machines": correlated,
        "shared_host_contention": shared_host_contention,
        "notes": notes,
    }


# --------------------------------------------------------------------------------------
# Rack / dependency / symptom tools (OpsGenie-Lite triage)
# --------------------------------------------------------------------------------------
RACK_HOT_C = 65.0  # peer temperature that counts as "hot" (idle/loaded healthy nodes sit well below this)


def _open_alerts(store: Any, machine_id: str) -> list[dict[str, Any]]:
    return [
        a for a in store.list_alerts(machine_id=machine_id, limit=25)
        if a["status"] in ("OPEN", "ACKNOWLEDGED")
    ]


def get_rack_status(store: Any, machine_id: str) -> dict[str, Any]:
    """Thermal state of every machine in the same rack (shared cooling/power domain)."""
    target = store.get_machine(machine_id)
    if not target or not target.get("rack"):
        return {"rack": None, "members": [], "peers_total": 0, "peers_hot": 0,
                "rack_thermal_event": False, "notes": ["Machine has no rack assignment"]}
    rack = target["rack"]
    members: list[dict[str, Any]] = []
    for m in store.list_machines():
        if m.get("rack") != rack:
            continue
        latest = store.latest_metric(m["machine_id"]) or {}
        temp = latest.get("temperature_c")
        members.append(
            {
                "machine_id": m["machine_id"],
                "hostname": m["hostname"],
                "is_target": m["machine_id"] == machine_id,
                "temperature_c": temp,
                "fan_rpm": latest.get("fan_rpm"),
                "cpu_percent": latest.get("cpu_percent"),
                "hot": temp is not None and temp >= RACK_HOT_C,
            }
        )
    peers = [m for m in members if not m["is_target"]]
    hot_peers = [m for m in peers if m["hot"]]
    target_row = next((m for m in members if m["is_target"]), {})
    event = bool(hot_peers) and bool(target_row.get("hot"))
    notes = []
    if event:
        notes.append(
            f"{len(hot_peers)} of {len(peers)} other machine(s) in {rack} are also hot: "
            + ", ".join(f"{m['hostname']} ({m['temperature_c']:.0f}C)" for m in hot_peers)
        )
    elif target_row.get("hot") and peers:
        notes.append(f"Only {target['hostname']} is hot in {rack}; {len(peers)} rack peer(s) are normal.")
    return {"rack": rack, "members": members, "peers_total": len(peers), "peers_hot": len(hot_peers),
            "rack_thermal_event": event, "notes": notes}


def get_dependency_impact(store: Any, machine_id: str) -> dict[str, Any]:
    """Walk the service dependency graph: which upstream is degraded / which dependents are affected."""
    machines = {m["machine_id"]: m for m in store.list_machines()}
    target = machines.get(machine_id)
    if not target:
        return {"upstream_alerting": [], "upstream_root_candidates": [], "downstream_alerting": [],
                "downstream_total": 0, "notes": []}
    alerting = {mid for mid in machines if _open_alerts(store, mid)}

    def upstream(mid: str) -> list[str]:
        return [u for u in (machines.get(mid, {}).get("depends_on") or []) if u in machines]

    # transitive upstream
    seen: set[str] = set()
    stack = list(upstream(machine_id))
    while stack:
        u = stack.pop()
        if u in seen:
            continue
        seen.add(u)
        stack.extend(upstream(u))
    up_alerting = sorted(u for u in seen if u in alerting)
    # roots = alerting upstream nodes that have no alerting upstream of their own
    roots = []
    for u in up_alerting:
        chain: set[str] = set()
        st = list(upstream(u))
        while st:
            x = st.pop()
            if x in chain:
                continue
            chain.add(x)
            st.extend(upstream(x))
        if not (chain & alerting):
            roots.append(u)

    # transitive downstream
    dependents: dict[str, list[str]] = {}
    for mid, m in machines.items():
        for dep in m.get("depends_on") or []:
            dependents.setdefault(dep, []).append(mid)
    down: set[str] = set()
    stack = list(dependents.get(machine_id, []))
    while stack:
        d = stack.pop()
        if d in down:
            continue
        down.add(d)
        stack.extend(dependents.get(d, []))
    down_alerting = sorted(d for d in down if d in alerting)

    host = lambda ids: [machines[i]["hostname"] for i in ids]  # noqa: E731
    notes = []
    if roots:
        notes.append(f"Upstream dependency degraded: {', '.join(host(roots))}")
    if down_alerting:
        notes.append(f"{len(down_alerting)} dependent service(s) alerting: {', '.join(host(down_alerting))}")
    return {
        "upstream_alerting": host(up_alerting),
        "upstream_root_candidates": host(roots),
        "downstream_alerting": host(down_alerting),
        "downstream_total": len(down),
        "notes": notes,
    }


def build_symptoms(
    latest: dict[str, Any],
    anomaly: dict[str, Any],
    rack: dict[str, Any],
    deps: dict[str, Any],
    corr: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the compact symptom signature used to search incident history."""
    z = (anomaly or {}).get("z_scores", {}) or {}
    return {
        "temperature_c": latest.get("temperature_c"),
        "cpu_percent": latest.get("cpu_percent"),
        "ram_percent": latest.get("ram_percent"),
        "disk_percent": latest.get("disk_percent"),
        "disk_io_errors": latest.get("disk_io_errors"),
        "fan_rpm": latest.get("fan_rpm"),
        "rack_peers_hot": (rack or {}).get("peers_hot", 0),
        "upstream_alerting": bool((deps or {}).get("upstream_root_candidates")),
        "downstream_alerting": len((deps or {}).get("downstream_alerting", [])),
        "host_contention": bool((corr or {}).get("shared_host_contention")),
        "net_spike": max(z.get("net_sent_per_sec", 0), z.get("net_recv_per_sec", 0)) >= 4.0,
    }
