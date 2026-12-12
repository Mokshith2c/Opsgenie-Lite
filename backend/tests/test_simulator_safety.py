import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.database.store import MemoryStore
from backend.main import create_app
from backend.ml.anomaly import PerMachineAnomalyDetector
from backend.security.safety import SafetyEngine
from backend.services.alerts import AlertService
from backend.simulation.datacenter import DataCenterSimulator


def _settings(mode="observe", real_enabled=False):
    return Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash", "enroll", mode, real_enabled, 14, 45, 120)


def test_simulator_tags_simulated_and_cascades_faults():
    store = MemoryStore()
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()
    sim = DataCenterSimulator(seed=7)

    # Warmup 20 ticks
    sim.step(store, det, alerts, steps=20)
    machines = store.list_machines()
    assert len(machines) == 5
    assert all(m["data_source"] == "SIMULATED" for m in machines)

    # Inject cascading DB slowdown
    sim.inject_fault("sim-db-01", "cascading_db_slowdown", intensity=1.2)
    res = sim.step(store, det, alerts, steps=2)
    assert res["alerts_triggered"] >= 1
    db_latest = store.latest_metric("sim-db-01")
    api_latest = store.latest_metric("sim-api-01")
    assert db_latest["cpu_percent"] >= 80.0
    assert api_latest["cpu_percent"] >= 60.0  # downstream cascade impact


def test_safety_engine_blocks_real_and_gates_simulated():
    store = MemoryStore()
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()
    safety = SafetyEngine()
    sim = DataCenterSimulator(seed=7)
    sim.step(store, det, alerts, steps=5)
    sim.inject_fault("sim-db-01", "cpu_saturation", intensity=1.0)

    # 1. observe mode blocks simulated execution
    res_obs = sim.apply_remediation("sim-db-01", "throttle_batch_job", _settings("observe", False), store, safety, human_approved=True)
    assert res_obs["executed"] is False
    assert res_obs["safety_decision"]["execution_mode"] == "DRY_RUN_ONLY"

    # 2. simulate mode allows SIMULATED execution and clears fault
    res_sim = sim.apply_remediation("sim-db-01", "throttle_batch_job", _settings("simulate", False), store, safety, human_approved=True)
    assert res_sim["executed"] is True
    assert res_sim["fault_cleared"] is True

    # 3. simulate mode allows simulated-only actions for REAL incidents (without changing real machines),
    #    while explicit real-machine control (execution_target="real") stays BLOCKED.
    real_m = {"machine_id": "m-real", "hostname": "prod-win", "os_name": "Windows 11", "platform": "windows", "data_source": "REAL", "token_hash": "x"}
    store.create_machine(real_m)
    dec_real_sim = safety.evaluate(_settings("simulate", False), store, real_m, "throttle_batch_job", human_approved=True)
    assert dec_real_sim.allowed_to_execute is True
    assert dec_real_sim.execution_mode == "SIMULATED_EXECUTION"

    dec_real_blocked = safety.evaluate(_settings("simulate", False), store, real_m, "throttle_batch_job", human_approved=True, execution_target="real")
    assert dec_real_blocked.allowed_to_execute is False
    assert dec_real_blocked.execution_mode == "BLOCKED"

    # 4. Real-machine changes stay blocked even under legacy controlled settings.
    dec_real_ok = safety.evaluate(_settings("controlled", True), store, real_m, "throttle_batch_job", human_approved=True)
    assert dec_real_ok.allowed_to_execute is False
    assert dec_real_ok.execution_mode == "BLOCKED"

    # 5. Unknown action never allowed
    dec_unknown = safety.evaluate(_settings("controlled", True), store, real_m, "rm_rf_root", human_approved=True)
    assert dec_unknown.allowed_to_execute is False


def test_simulated_state_change_requires_operator_approval():
    store = MemoryStore()
    sim = DataCenterSimulator(seed=7)
    sim.ensure_nodes_registered(store)
    sim.inject_fault("sim-db-01", "cpu_saturation")
    decision = SafetyEngine().evaluate(
        _settings("simulate"), store, store.get_machine("sim-db-01"), "throttle_batch_job"
    )
    assert decision.allowed_to_execute is False
    assert decision.requires_human_approval is True


def test_legacy_controlled_settings_never_dispatch_real_machine_actions():
    store = MemoryStore()
    sim = DataCenterSimulator(seed=7)
    store.create_machine(
        {
            "machine_id": "real-node",
            "hostname": "real-node",
            "data_source": "REAL",
            "token_hash": "token",
        }
    )

    result = sim.apply_remediation(
        "real-node",
        "throttle_batch_job",
        _settings("controlled", True),
        store,
        SafetyEngine(),
        human_approved=True,
    )

    assert result["executed"] is False
    assert result["safety_decision"]["execution_mode"] == "BLOCKED"
    assert "Only simulated remediation is supported" in result["message"]
    assert not any(
        entry["action"] == "controlled_remediation_dispatched"
        for entry in store.list_audit_logs()
    )


def test_legacy_real_remediation_environment_flag_is_ignored(monkeypatch):
    from backend.config import load_settings
    monkeypatch.setenv("REAL_REMEDIATION_ENABLED", "true")
    monkeypatch.setenv("DASHBOARD_API_KEY", "dash")
    monkeypatch.setenv("AGENT_ENROLLMENT_KEY", "enroll")
    assert load_settings().real_remediation_enabled is False


def test_simulator_audit_log_records_proposed_rejected_approved_and_blocked_real():
    store = MemoryStore()
    client = TestClient(create_app(_settings("simulate", False), store))
    hdr = {"X-API-Key": "dash"}

    client.post("/api/v1/simulator/step", json={"steps": 21}, headers=hdr)
    client.post("/api/v1/simulator/inject", json={"machine_id": "sim-db-01", "fault_type": "cpu_saturation", "intensity": 1.0}, headers=hdr)
    client.post("/api/v1/simulator/step", json={"steps": 3}, headers=hdr)

    inc = client.post("/api/v1/incidents/analyze", json={"machine_id": "sim-db-01"}, headers=hdr).json()
    inc_id = inc["incident_id"]

    # 1. Proposed action logged with incident_id
    proposed = client.get(f"/api/v1/simulator/audit?incident_id={inc_id}", headers=hdr).json()
    assert proposed["count"] == 1
    assert proposed["logs"][0]["decision"] == "PROPOSED"
    assert proposed["logs"][0]["execution_status"] == "PENDING_APPROVAL"
    assert proposed["logs"][0]["incident_id"] == inc_id

    # 2. Explicit operator rejection logged and fault remains active
    rej = client.post(
        f"/api/v1/incidents/{inc_id}/approve-remediation",
        json={"action_id": "throttle_batch_job", "approved_by": "op1", "approved": False},
        headers=hdr,
    ).json()
    assert rej["execution"]["executed"] is False
    logs_after_rej = client.get(f"/api/v1/simulator/audit?incident_id={inc_id}", headers=hdr).json()["logs"]
    assert logs_after_rej[0]["decision"] == "REJECTED"
    assert logs_after_rej[0]["execution_status"] == "NOT_EXECUTED"

    # 3. Approval & execution logged
    app_res = client.post(
        f"/api/v1/incidents/{inc_id}/approve-remediation",
        json={"action_id": "throttle_batch_job", "approved_by": "op1", "approved": True},
        headers=hdr,
    ).json()
    assert app_res["execution"]["executed"] is True
    logs_after_app = client.get(f"/api/v1/simulator/audit?incident_id={inc_id}", headers=hdr).json()["logs"]
    assert logs_after_app[0]["decision"] == "APPROVED"
    assert logs_after_app[0]["execution_status"] == "EXECUTED"
    assert logs_after_app[0]["fault_cleared"] is True
    assert logs_after_app[0]["ts"]

    # 4. Blocked real-machine control attempt logged
    reg = client.post(
        "/api/v1/machines/register",
        json={"hostname": "real-win", "os_name": "Windows 11", "platform": "windows"},
        headers={"X-Enrollment-Key": "enroll"},
    ).json()
    real_rem = client.post(
        "/api/v1/simulator/remediate",
        json={"machine_id": reg["machine_id"], "action_id": "throttle_batch_job", "human_approved": True, "execution_target": "real"},
        headers=hdr,
    ).json()
    assert real_rem["executed"] is False
    all_logs = client.get("/api/v1/simulator/audit", headers=hdr).json()["logs"]
    assert all_logs[0]["decision"] == "BLOCKED"
    assert all_logs[0]["execution_status"] == "BLOCKED"
    assert all_logs[0]["machine_id"] == reg["machine_id"]


def test_simulator_audit_log_fails_closed_when_audit_write_fails(monkeypatch):
    store = MemoryStore()
    sim = DataCenterSimulator(seed=7)
    sim.ensure_nodes_registered(store)
    sim.inject_fault("sim-db-01", "cpu_saturation", intensity=1.0)

    def _boom(_entry):
        raise RuntimeError("audit storage unavailable")

    monkeypatch.setattr(store, "record_simulator_audit", _boom)
    res = sim.apply_remediation(
        "sim-db-01",
        "throttle_batch_job",
        _settings("simulate", False),
        store,
        SafetyEngine(),
        human_approved=True,
        incident_id="inc-failclosed",
    )
    assert res["executed"] is False
    assert res["audit_failed"] is True
    assert res["safety_decision"]["execution_mode"] == "BLOCKED"
    assert "sim-db-01" in sim.active_faults  # Fault NOT cleared when audit write fails
