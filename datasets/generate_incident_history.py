"""Reproducible synthetic incident history + runbooks (data_source = SIMULATED).

Run from the project root:   python -m datasets.generate_incident_history
Writes datasets/historical_incidents.json and datasets/runbooks.json.

The history deliberately contains realistic ambiguity so retrieval is not trivial:
  * CPU-bound jobs that also run hot (look like thermal faults but rack peers are normal)
  * sensors missing on a share of incidents
  * overlapping symptoms between cascades and saturation
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from backend.services.incident_memory import signature_tags

OUT_DIR = Path(__file__).resolve().parent
RACKS = ["rack-a", "rack-b", "rack-c", "rack-d"]
ROLES = ["frontend", "api", "database", "cache", "worker"]

RUNBOOKS = {
    "cooling_failure": {
        "title": "Rack cooling / airflow failure",
        "summary": "Several servers in one rack run hot with fans pinned high: the cooling domain, not a single host, is failing.",
        "checks": ["Compare inlet/exhaust temperature across all servers in the rack", "Check CRAC/CRAH unit status and chilled-water supply", "Look for blocked airflow (blanking panels, cabling, doors)"],
        "actions": ["inspect_rack_cooling", "migrate_workload", "raise_alert", "open_hardware_ticket"],
        "escalation": "Page facilities on-call immediately; thermal shutdown risk above 90C.",
        "expected_resolution_minutes": 90,
    },
    "fan_failure": {
        "title": "Single-node fan failure",
        "summary": "One server overheats while rack peers are normal and its fan speed is near zero.",
        "checks": ["Read fan RPM sensors (BMC/IPMI)", "Confirm rack peers are within normal temperature"],
        "actions": ["migrate_workload", "open_hardware_ticket", "raise_alert"],
        "escalation": "Hardware ticket; drain the node before it thermally throttles or shuts down.",
        "expected_resolution_minutes": 60,
    },
    "cpu_saturation": {
        "title": "Runaway / CPU-bound workload",
        "summary": "High CPU from one process or batch job. Temperature may rise with load but rack peers stay normal.",
        "checks": ["Identify top CPU process", "Check for recent deploy or batch schedule"],
        "actions": ["throttle_batch_job", "scale_worker_pool"],
        "escalation": "Escalate to service owner if saturation persists after throttling.",
        "expected_resolution_minutes": 20,
    },
    "memory_leak": {
        "title": "Memory leak / pressure",
        "summary": "RAM climbs steadily toward capacity, often with one growing process.",
        "checks": ["Identify top memory process and growth rate", "Check recent releases"],
        "actions": ["restart_noncritical_service", "clear_temp_cache"],
        "escalation": "Open a defect for the owning team if the leak recurs.",
        "expected_resolution_minutes": 30,
    },
    "disk_pressure": {
        "title": "Disk space exhaustion",
        "summary": "Disk usage high from log or cache growth.",
        "checks": ["Find the largest directories", "Check log rotation"],
        "actions": ["rotate_logs", "clear_temp_cache"],
        "escalation": "Expand the volume if usage returns within a day.",
        "expected_resolution_minutes": 25,
    },
    "disk_failing": {
        "title": "Failing disk (I/O errors)",
        "summary": "Rising disk I/O errors with I/O wait and degraded performance indicate failing hardware.",
        "checks": ["Read SMART data / kernel I/O error log", "Check RAID/array health"],
        "actions": ["migrate_workload", "open_hardware_ticket", "raise_alert"],
        "escalation": "Replace the disk; verify backups before touching the array.",
        "expected_resolution_minutes": 120,
    },
    "network_congestion": {
        "title": "Network congestion / traffic spike",
        "summary": "Traffic far above baseline with elevated CPU on ingress nodes.",
        "checks": ["Identify top talkers", "Check for DDoS / retry storms"],
        "actions": ["throttle_batch_job", "scale_worker_pool"],
        "escalation": "Engage network on-call if upstream links are saturated.",
        "expected_resolution_minutes": 35,
    },
    "cascading_db_slowdown": {
        "title": "Cascading slowdown from a shared dependency",
        "summary": "A saturated upstream service (database) degrades its dependents; fix the upstream, not the victims.",
        "checks": ["Trace dependency graph to the earliest alerting node", "Check slow queries and connection pool saturation"],
        "actions": ["throttle_batch_job", "scale_worker_pool", "restart_noncritical_service"],
        "escalation": "Page database owner; shed non-critical load.",
        "expected_resolution_minutes": 45,
    },
    "host_vm_contention": {
        "title": "Host / VM resource contention",
        "summary": "Guest and host share physical hardware and compete for CPU/RAM.",
        "checks": ["Compare host and guest utilisation", "Check noisy neighbour VMs"],
        "actions": ["quarantine_noisy_pod", "throttle_batch_job"],
        "escalation": "Rebalance VM placement.",
        "expected_resolution_minutes": 40,
    },
}

# category -> (weight, builder(rng) -> symptoms, root_cause text)
def _u(rng, lo, hi):
    return float(round(rng.uniform(lo, hi), 1))


def _cooling(rng):
    return {"temperature_c": _u(rng, 80, 98), "cpu_percent": _u(rng, 55, 95), "ram_percent": _u(rng, 35, 60),
            "disk_percent": _u(rng, 30, 60), "fan_rpm": _u(rng, 7000, 9200), "rack_peers_hot": int(rng.integers(1, 4))}


def _fan(rng):
    return {"temperature_c": _u(rng, 78, 96), "cpu_percent": _u(rng, 40, 90), "ram_percent": _u(rng, 35, 60),
            "disk_percent": _u(rng, 30, 60), "fan_rpm": _u(rng, 0, 600), "rack_peers_hot": 0}


def _cpu(rng):
    hot = rng.random() < 0.18  # load-induced heat, peers normal (ambiguity vs thermal faults)
    return {"temperature_c": _u(rng, 75, 83) if hot else _u(rng, 52, 72), "cpu_percent": _u(rng, 86, 99),
            "ram_percent": _u(rng, 35, 65), "disk_percent": _u(rng, 30, 65), "fan_rpm": _u(rng, 4800, 6200),
            "rack_peers_hot": 0}


def _mem(rng):
    return {"temperature_c": _u(rng, 45, 62), "cpu_percent": _u(rng, 30, 65), "ram_percent": _u(rng, 88, 98),
            "disk_percent": _u(rng, 30, 65), "fan_rpm": _u(rng, 4000, 5000), "rack_peers_hot": 0}


def _disk(rng):
    return {"temperature_c": _u(rng, 42, 58), "cpu_percent": _u(rng, 15, 45), "ram_percent": _u(rng, 35, 65),
            "disk_percent": _u(rng, 88, 99), "fan_rpm": _u(rng, 3800, 4600), "rack_peers_hot": 0}


def _diskfail(rng):
    return {"temperature_c": _u(rng, 42, 60), "cpu_percent": _u(rng, 30, 62), "ram_percent": _u(rng, 35, 65),
            "disk_percent": _u(rng, 40, 80), "disk_io_errors": int(rng.integers(4, 90)), "fan_rpm": _u(rng, 3800, 4800),
            "rack_peers_hot": 0}


def _net(rng):
    return {"temperature_c": _u(rng, 48, 65), "cpu_percent": _u(rng, 60, 88), "ram_percent": _u(rng, 35, 60),
            "disk_percent": _u(rng, 30, 60), "fan_rpm": _u(rng, 4400, 5600), "net_spike": True, "rack_peers_hot": 0}


def _cascade(rng):
    victim = rng.random() < 0.55
    sym = {"temperature_c": _u(rng, 50, 68), "cpu_percent": _u(rng, 60, 99) if victim else _u(rng, 85, 99),
           "ram_percent": _u(rng, 70, 95),
           "disk_percent": _u(rng, 40, 65), "fan_rpm": _u(rng, 4800, 6000), "rack_peers_hot": 0}
    if victim:
        sym["upstream_alerting"] = True
        sym["net_spike"] = bool(rng.random() < 0.6)
    else:
        sym["downstream_alerting"] = int(rng.integers(2, 5))
    return sym


def _hostvm(rng):
    return {"temperature_c": _u(rng, 55, 70), "cpu_percent": _u(rng, 80, 95), "ram_percent": _u(rng, 78, 92),
            "disk_percent": _u(rng, 35, 60), "fan_rpm": _u(rng, 4800, 5800), "host_contention": True, "rack_peers_hot": 0}


PROFILES = {
    "cooling_failure": (0.15, _cooling, "Rack cooling (CRAC/airflow) failure"),
    "fan_failure": (0.09, _fan, "Server fan failure"),
    "cpu_saturation": (0.20, _cpu, "Runaway CPU-bound workload"),
    "memory_leak": (0.12, _mem, "Memory leak in a long-running service"),
    "disk_pressure": (0.10, _disk, "Disk filled by logs/cache"),
    "disk_failing": (0.10, _diskfail, "Failing disk with I/O errors"),
    "network_congestion": (0.07, _net, "Traffic spike / network congestion"),
    "cascading_db_slowdown": (0.10, _cascade, "Upstream database saturation cascading to dependents"),
    "host_vm_contention": (0.07, _hostvm, "Host/VM resource contention"),
}

ACTIONS = {c: rb["actions"] for c, rb in RUNBOOKS.items()}
RES_MINUTES = {c: rb["expected_resolution_minutes"] for c, rb in RUNBOOKS.items()}


def generate(n: int = 240, seed: int = 2026) -> list[dict]:
    rng = np.random.default_rng(seed)
    cats = list(PROFILES)
    weights = np.array([PROFILES[c][0] for c in cats])
    weights = weights / weights.sum()
    t0 = datetime(2025, 1, 6, 8, 0, tzinfo=timezone.utc)
    rows = []
    for i in range(n):
        cat = str(rng.choice(cats, p=weights))
        _, builder, cause = PROFILES[cat]
        sym = builder(rng)
        # realism: some servers have no thermal / fan sensors reported
        if cat not in ("cooling_failure", "fan_failure") and rng.random() < 0.10:
            sym["temperature_c"] = None
            sym["fan_rpm"] = None
        actions = list(ACTIONS[cat])
        if rng.random() < 0.3:
            actions = actions[: max(1, len(actions) - 1)]
        outcome = "resolved" if rng.random() > 0.12 else "recurred"
        res = max(5, int(RES_MINUTES[cat] * rng.uniform(0.5, 1.8)))
        rows.append(
            {
                "incident_id": f"hist-{i + 1:04d}",
                "opened_at": (t0 + timedelta(hours=int(i * 31 + rng.integers(0, 12)))).isoformat(),
                "hostname": f"srv-{rng.choice(ROLES)}-{int(rng.integers(1, 30)):02d}",
                "rack": str(rng.choice(RACKS)),
                "category": cat,
                "root_cause": cause,
                "symptoms": sym,
                "tags": signature_tags(sym),
                "actions_taken": actions,
                "outcome": outcome,
                "resolution_minutes": res,
                "data_source": "SIMULATED",
            }
        )
    return rows


def main() -> None:
    rows = generate()
    (OUT_DIR / "historical_incidents.json").write_text(json.dumps(rows, indent=1), encoding="utf-8")
    (OUT_DIR / "runbooks.json").write_text(json.dumps(RUNBOOKS, indent=1), encoding="utf-8")
    from collections import Counter
    print(f"Wrote {len(rows)} incidents and {len(RUNBOOKS)} runbooks to {OUT_DIR}")
    print(dict(Counter(r["category"] for r in rows)))


if __name__ == "__main__":
    main()
