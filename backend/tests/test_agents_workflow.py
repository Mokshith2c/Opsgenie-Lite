from backend.config import Settings
from backend.database.store import MemoryStore, utcnow
from backend.ml.anomaly import PerMachineAnomalyDetector
from backend.security.safety import SafetyEngine
from backend.services.alerts import AlertService
from backend.services.ingestion import process_metric_sample
from backend.workflows.incident_graph import run_incident_investigation


def _settings(mode="observe", real_enabled=False):
    return Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash", "enroll", mode, real_enabled, 14, 45, 120)


def test_single_investigator_uses_host_evidence_and_safety_gate():
    store = MemoryStore()
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()
    safety = SafetyEngine()
    settings = _settings(mode="observe", real_enabled=False)

    host = {"machine_id": "m-win", "hostname": "win-laptop", "os_name": "Windows 11", "platform": "windows", "data_source": "REAL", "host_machine_id": None, "token_hash": "h1", "last_seen": utcnow()}
    vm = {"machine_id": "m-ubu", "hostname": "ubuntu-vm", "os_name": "Ubuntu 24.04", "platform": "linux", "data_source": "REAL", "host_machine_id": "m-win", "token_hash": "h2", "last_seen": utcnow()}
    store.create_machine(host)
    store.create_machine(vm)

    # Feed elevated CPU on both host and guest VM
    for _ in range(3):
        process_metric_sample(
            store, det, alerts, host,
            {"cpu_percent": 92.0, "ram_percent": 65.0, "disk_percent": 50.0, "net_bytes_sent": 100, "net_bytes_recv": 200},
        )
        process_metric_sample(
            store, det, alerts, vm,
            {
                "cpu_percent": 95.0, "ram_percent": 70.0, "disk_percent": 40.0,
                "net_bytes_sent": 100, "net_bytes_recv": 200,
                "top_cpu_processes": [{"name": "stress-ng", "pid": 4242, "cpu_percent": 85.0, "memory_percent": 12.0}],
            },
        )

    incident = run_incident_investigation(store, settings, det, safety, machine_id="m-ubu")
    assert incident["severity"] == "CRITICAL"
    assert incident["status"] == "OPEN"
    assert incident["analysis_method"] == "deterministic_fallback"
    assert [step["agent"] for step in incident["reasoning_trace"][:3]] == [
        "monitoring", "ai_investigator", "remediation"
    ]
    assert incident["correlation_summary"]["shared_host_contention"] is True
    assert "stress-ng" in incident["primary_cause"]
    # Observe mode holds unapproved simulated action in DRY_RUN_ONLY; real target control stays blocked.
    assert incident["remediation_plan"]["safety_decision"]["allowed_to_execute"] is False
    assert incident["remediation_plan"]["safety_decision"]["execution_mode"] == "DRY_RUN_ONLY"
