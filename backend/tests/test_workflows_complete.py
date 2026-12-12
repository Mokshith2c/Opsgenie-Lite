import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.database.store import MemoryStore
from backend.main import create_app

HDR = {"X-API-Key": "dash-key"}


def _client(mode: str = "observe") -> TestClient:
    settings = Settings(
        "development", "127.0.0.1", 8000, "memory", "", "",
        "dash-key", "enroll-key", mode, False, 14, 45, 120,
    )
    return TestClient(create_app(settings, MemoryStore()))


def test_mode_toggle_and_full_remediation_recovery():
    c = _client("observe")

    # 1. Cannot switch to 'controlled' via API
    assert c.post("/api/v1/simulator/mode", json={"mode": "controlled"}, headers=HDR).status_code == 422

    # 2. Switch safely from observe -> simulate
    r = c.post("/api/v1/simulator/mode", json={"mode": "simulate"}, headers=HDR)
    assert r.status_code == 200
    assert r.json()["operating_mode"] == "simulate"
    assert r.json()["real_remediation_enabled"] is False

    # 3. Warm up, inject fault, trigger alert, diagnose, and approve remediation
    assert c.post("/api/v1/simulator/step", json={"steps": 20}, headers=HDR).status_code == 200
    assert c.post(
        "/api/v1/simulator/inject",
        json={"machine_id": "sim-db-01", "fault_type": "cpu_saturation", "intensity": 1.0},
        headers=HDR,
    ).status_code == 200
    assert c.post("/api/v1/simulator/step", json={"steps": 3}, headers=HDR).status_code == 200

    inc = c.post("/api/v1/incidents/analyze", json={"machine_id": "sim-db-01"}, headers=HDR).json()
    res = c.post(
        f"/api/v1/incidents/{inc['incident_id']}/approve-remediation",
        json={"action_id": "throttle_batch_job"},
        headers=HDR,
    ).json()

    assert res["execution"]["executed"] is True
    assert res["incident"]["status"] == "MITIGATED"
    assert "throttle_batch_job" in res["incident"]["remediation_plan"]["executed_actions"]
    assert res["incident"]["remediation_plan"]["execution_history"][-1]["effective"] is True

    # Post-fix clean readings should return server to HEALTHY and auto-resolve alerts
    health = c.get("/api/v1/machines/sim-db-01/health", headers=HDR).json()
    assert health["status"] == "HEALTHY"
    open_db_alerts = c.get("/api/v1/alerts?status=OPEN&machine_id=sim-db-01", headers=HDR).json()
    assert open_db_alerts["count"] == 0

    # 4. Resolve incident manually completes lifecycle
    resolved = c.post(f"/api/v1/incidents/{inc['incident_id']}/resolve", headers=HDR).json()
    assert resolved["status"] == "RESOLVED"


def test_legacy_controlled_mode_can_switch_to_simulation_safely():
    c = _client("controlled")
    response = c.post("/api/v1/simulator/mode", json={"mode": "simulate"}, headers=HDR)
    assert response.status_code == 200
    assert response.json()["operating_mode"] == "simulate"
    assert c.get("/api/v1/status", headers=HDR).json()["real_remediation_enabled"] is False


def test_resolve_all_alerts_and_delete_machine():
    c = _client("simulate")
    reg = c.post(
        "/api/v1/machines/register",
        json={"hostname": "temp-win", "os_name": "Windows 11", "platform": "windows"},
        headers={"X-Enrollment-Key": "enroll-key"},
    ).json()
    mid, tok = reg["machine_id"], reg["agent_token"]

    sample = {
        "cpu_percent": 98.0,
        "ram_percent": 97.0,
        "disk_percent": 40.0,
        "net_bytes_sent": 100,
        "net_bytes_recv": 200,
    }
    assert c.post("/api/v1/metrics", json=sample, headers={"Authorization": f"Bearer {tok}"}).status_code == 202
    assert c.get(f"/api/v1/alerts?status=OPEN&machine_id={mid}", headers=HDR).json()["count"] >= 2

    bulk = c.post(f"/api/v1/alerts/resolve-all?machine_id={mid}", headers=HDR).json()
    assert bulk["resolved_count"] >= 2
    assert c.get(f"/api/v1/alerts?status=OPEN&machine_id={mid}", headers=HDR).json()["count"] == 0

    del_res = c.delete(f"/api/v1/machines/{mid}", headers=HDR)
    assert del_res.status_code == 200 and del_res.json()["deleted"] is True
    assert c.get(f"/api/v1/machines/{mid}/health", headers=HDR).status_code == 404
    assert c.delete(f"/api/v1/machines/{mid}", headers=HDR).status_code == 404
