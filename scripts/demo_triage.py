"""OpsGenie-Lite triage demo: the problem-statement example, end to end.

A rack's cooling fails -> servers show high temperature + high CPU + reduced performance.
The agent correlates alerts, identifies a cooling problem, retrieves similar past incidents and
recommends: check rack cooling / move workload / raise alert (all gated by the Safety Engine).

Usage:  python -m scripts.demo_triage [cooling_failure|fan_failure|disk_failing|cascading_db_slowdown]
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.config import Settings  # noqa: E402
from backend.database.store import MemoryStore  # noqa: E402
from backend.ml.anomaly import PerMachineAnomalyDetector  # noqa: E402
from backend.security.safety import SafetyEngine  # noqa: E402
from backend.services.alert_triage import group_alerts  # noqa: E402
from backend.services.alerts import AlertService  # noqa: E402
from backend.simulation.datacenter import DataCenterSimulator  # noqa: E402
from backend.workflows.incident_graph import run_incident_investigation  # noqa: E402

TARGETS = {"cooling_failure": "sim-db-01", "fan_failure": "sim-web-01",
           "disk_failing": "sim-worker-01", "cascading_db_slowdown": "sim-db-01"}


def main(fault: str = "cooling_failure") -> None:
    target = TARGETS[fault]
    settings = Settings("development", "127.0.0.1", 8000, "memory", "", "", "k", "e", "simulate", False, 14, 45, 120)
    store, det, alerts, sim = MemoryStore(), PerMachineAnomalyDetector(min_samples=20), AlertService(), DataCenterSimulator(seed=7)

    print(f"1. Warm up 5-node simulated data center, then inject '{fault}' on {target}")
    sim.step(store, det, alerts, steps=25)
    sim.inject_fault(target, fault, 1.0)
    sim.step(store, det, alerts, steps=16)
    m = store.latest_metric(target)
    print(f"   {target}: temp={m['temperature_c']}C cpu={m['cpu_percent']}% fan={m['fan_rpm']:.0f}rpm io_errors={m['disk_io_errors']}")

    g = group_alerts(store)
    print(f"\n2. Alert triage: {g['raw_alert_count']} raw alerts -> {g['cluster_count']} probable cause(s) ({g['noise_reduction_pct']}% less noise)")
    for c in g["clusters"]:
        print(f"   - {c['kind']} origin={c['probable_origin']} machines={c['machines']}")

    inc = run_incident_investigation(store, settings, det, SafetyEngine(), target)
    print(f"\n3. Agent investigation ({inc['planner']} planner)")
    for step in inc["reasoning_trace"]:
        print(f"   [{step['agent']}] {step['summary']}")
    print(f"\n   ROOT CAUSE ({inc['confidence']:.0%}): {inc['primary_cause']}")
    print("   Similar past incidents:")
    for s in inc["similar_incidents"]:
        print(f"     {s['incident_id']} {s['category']} sim={s['similarity']:.2f} actions={s['actions_taken']}")
    print("   Recommended plan:")
    for st in inc["remediation_plan"]["steps"]:
        print(f"     - {st['action_id']} (risk {st['risk']}) -> {st['safety_decision']['execution_mode']}")

    action = inc["remediation_plan"]["recommended_action"]
    res = sim.apply_remediation(target, action, settings, store, SafetyEngine(), human_approved=True)
    print(f"\n4. Operator approves '{action}': {res['message']}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "cooling_failure")
