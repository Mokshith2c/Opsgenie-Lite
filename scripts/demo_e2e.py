"""End-to-end OpsGenie-Lite demo script (runs against in-memory FastAPI app).

Demonstrates:
1. REAL machine enrollment (Windows host + linked Ubuntu VirtualBox guest)
2. Data-Center Simulator warmup (22 ticks) + cascading DB fault injection
3. Threshold and rolling-baseline alert generation
4. Single-investigator workflow with explainable evidence and tool-call trace
5. Safety Engine enforcement (blocking real-machine actions, requiring approved simulation)

Usage:
    python -m scripts.demo_e2e
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from backend.config import Settings  # noqa: E402
from backend.database.store import MemoryStore  # noqa: E402
from backend.main import create_app  # noqa: E402


def main() -> int:
    settings = Settings(
        "development", "127.0.0.1", 8000, "memory", "", "",
        "demo-dash-key", "demo-enroll-key", "simulate", False, 14, 45, 120,
    )
    client = TestClient(create_app(settings, MemoryStore()))
    dash = {"X-API-Key": "demo-dash-key"}

    print("=== 1. Enrolling Windows Host + Linked Ubuntu VirtualBox VM ===")
    win = client.post(
        "/api/v1/machines/register",
        json={"hostname": "win-workstation", "os_name": "Windows 11", "platform": "windows"},
        headers={"X-Enrollment-Key": "demo-enroll-key"},
    ).json()
    ubu = client.post(
        "/api/v1/machines/register",
        json={
            "hostname": "ubuntu-vbox",
            "os_name": "Ubuntu 24.04 LTS",
            "platform": "linux",
            "host_machine_id": win["machine_id"],
        },
        headers={"X-Enrollment-Key": "demo-enroll-key"},
    ).json()
    print(f"Windows ID: {win['machine_id']} | Ubuntu VM ID: {ubu['machine_id']} (linked to host)")

    sample = {
        "cpu_percent": 35.0, "ram_percent": 52.0, "disk_percent": 48.0,
        "net_bytes_sent": 50000, "net_bytes_recv": 90000,
        "net_sent_per_sec": 12000, "net_recv_per_sec": 21000,
        "temperature_c": None,
        "top_cpu_processes": [{"name": "python.exe", "pid": 1234, "cpu_percent": 14.0, "memory_percent": 4.2}],
    }
    client.post("/api/v1/metrics", json=sample, headers={"Authorization": f"Bearer {win['agent_token']}"})
    client.post("/api/v1/metrics", json=sample, headers={"Authorization": f"Bearer {ubu['agent_token']}"})

    print("\n=== 2. Simulator Warmup (22 ticks) + Cascading DB Fault ===")
    client.post("/api/v1/simulator/step", json={"steps": 22}, headers=dash)
    client.post(
        "/api/v1/simulator/inject",
        json={"machine_id": "sim-db-01", "fault_type": "cascading_db_slowdown", "intensity": 1.2},
        headers=dash,
    )
    step_res = client.post("/api/v1/simulator/step", json={"steps": 3}, headers=dash).json()
    print(f"Tick {step_res['tick_count']} | Active alerts triggered: {step_res['alerts_triggered']}")

    print("\n=== 3. Running Single-Investigator Analysis on sim-db-01 ===")
    inc = client.post("/api/v1/incidents/analyze", json={"machine_id": "sim-db-01"}, headers=dash).json()
    print(f"Incident {inc['incident_id']} via {inc['orchestrator']} | Severity: {inc['severity']}")
    print(f"Primary cause: {inc['primary_cause']}")
    for step in inc["reasoning_trace"]:
        print(f"  - [{step['agent']}] {step['summary']}")

    print("\n=== 4. Safety Engine Verification ===")
    sim_rem = client.post(
        "/api/v1/simulator/remediate",
        json={"machine_id": "sim-db-01", "action_id": "restart_noncritical_service", "human_approved": True},
        headers=dash,
    ).json()
    print(f"SIMULATED node remediation -> executed={sim_rem['executed']} ({sim_rem['safety_decision']['execution_mode']})")

    real_rem = client.post(
        "/api/v1/simulator/remediate",
        json={"machine_id": win["machine_id"], "action_id": "restart_noncritical_service", "human_approved": True},
        headers=dash,
    ).json()
    print(f"REAL node remediation      -> executed={real_rem['executed']} ({real_rem['safety_decision']['execution_mode']})")
    print(f"Reason: {real_rem['safety_decision']['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
