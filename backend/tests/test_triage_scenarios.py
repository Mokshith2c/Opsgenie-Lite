"""OpsGenie-Lite triage scenarios: thermal/cooling, hardware, cascades, history retrieval,
LLM tool-calling (fake model), alert grouping and safety of simulated remediation."""
import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
import warnings

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.database.store import MemoryStore, build_store, utcnow
from backend.agents.evidence_planner import default_llm_factory
from backend.main import create_app
from backend.ml.anomaly import PerMachineAnomalyDetector
from backend.security.safety import SafetyEngine
from backend.services.alert_triage import group_alerts
from backend.services.alerts import AlertService
from backend.services.incident_memory import IncidentMemory, live_incidents_from_store, signature_tags
from backend.services.ingestion import process_metric_sample
from backend.simulation.datacenter import DataCenterSimulator
from backend.workflows.incident_graph import run_incident_investigation
from datasets.generate_incident_history import PROFILES, RUNBOOKS, generate


def _settings(mode="simulate", **kw):
    return Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash", "enroll", mode, False, 14, 45, 120, **kw)


def _world(fault=None, target="sim-db-01", ticks=14, seed=7):
    store, det, al, sim = MemoryStore(), PerMachineAnomalyDetector(min_samples=20), AlertService(), DataCenterSimulator(seed=seed)
    sim.step(store, det, al, steps=25)
    if fault:
        sim.inject_fault(target, fault, 1.0)
        sim.step(store, det, al, steps=ticks)
    return store, det, al, sim


def _investigate(store, det, machine_id, **kw):
    return run_incident_investigation(store, _settings(), det, SafetyEngine(), machine_id, **kw)


# ---------------------------------------------------------------- the brief's flagship example
def test_high_temp_high_cpu_reduced_performance_is_cooling_failure():
    store, det, _, _ = _world("cooling_failure", "sim-db-01", 18)
    m = store.latest_metric("sim-db-01")
    assert m["temperature_c"] >= 80 and m["cpu_percent"] >= 55 and m["fan_rpm"] >= 7000
    inc = _investigate(store, det, "sim-db-01")
    assert inc["primary_category"] == "cooling_failure"
    assert inc["severity"] == "CRITICAL"
    steps = [s["action_id"] for s in inc["remediation_plan"]["steps"]]
    assert steps == ["inspect_rack_cooling", "migrate_workload", "raise_alert"]
    assert inc["remediation_plan"]["recommended_action"] == "migrate_workload"
    # incident history was actually consulted
    assert inc["similar_incidents"] and inc["similar_incidents"][0]["category"] == "cooling_failure"
    tools = [c["tool"] for c in inc["tool_calls"]]
    assert {"get_rack_status", "get_dependency_impact", "find_similar_incidents", "lookup_runbook"} <= set(tools)
    assert inc["runbook"]["title"].startswith("Rack cooling")
    assert inc["correlation_summary"]["notes"]  # rack peer evidence surfaced


def test_cooling_failure_seen_from_rack_peer_and_not_from_other_rack():
    store, det, _, _ = _world("cooling_failure", "sim-db-01", 14)
    assert _investigate(store, det, "sim-cache-01")["primary_category"] == "cooling_failure"  # same rack-b
    healthy = _investigate(store, det, "sim-web-01")  # rack-a unaffected
    assert healthy["primary_category"] != "cooling_failure"


def test_fan_failure_is_single_node_not_rack_event():
    store, det, _, _ = _world("fan_failure", "sim-web-01", 10)
    inc = _investigate(store, det, "sim-web-01")
    assert inc["primary_category"] == "fan_failure"


def test_successful_llm_without_verified_evidence_does_not_invent_a_cause():
    store, det, _, _ = _world("fan_failure", "sim-web-01", 10)
    fake = _FakeLLM([
        {"content": "The fan is broken."},
        {"content": "The fan is broken."},
    ])
    inc = _investigate(store, det, "sim-web-01", llm_factory=lambda s: fake)
    assert inc["analysis_method"] == "llm_tool_calling"
    assert inc["primary_category"] == "unknown"
    assert inc["confidence"] == 0
    assert inc["hypotheses"] == []
    assert inc["remediation_plan"]["steps"][0]["action_id"] == "inspect_only"


def test_failing_disk_detected_from_io_errors_not_disk_percent():
    store, det, _, _ = _world("disk_failing", "sim-worker-01", 10)
    inc = _investigate(store, det, "sim-worker-01")
    assert inc["primary_category"] == "disk_failing"
    assert store.latest_metric("sim-worker-01")["disk_percent"] < 85


def test_cascade_origin_vs_victim():
    store, det, _, _ = _world("cascading_db_slowdown", "sim-db-01", 6)
    origin = _investigate(store, det, "sim-db-01")
    assert origin["primary_category"] == "cascading_db_slowdown"
    assert origin["remediation_plan"]["recommended_action"] == "throttle_batch_job"
    victim = _investigate(store, det, "sim-api-01")
    assert victim["primary_category"] == "cascading_db_slowdown"
    assert "sim-db-01" in victim["primary_cause"]
    assert victim["remediation_plan"]["recommended_action"] != "throttle_batch_job"
    assert "sim-db-01" in victim["remediation_plan"]["target_note"]


def test_hot_cpu_bound_node_with_normal_rack_peers_is_not_cooling():
    store, det, al = MemoryStore(), PerMachineAnomalyDetector(min_samples=20), AlertService()
    base = {"net_bytes_sent": 1, "net_bytes_recv": 1, "net_sent_per_sec": 100, "net_recv_per_sec": 100, "load_avg_1m": 1.0}
    machines = []
    for i in range(3):
        m = {"machine_id": f"m{i}", "hostname": f"h{i}", "os_name": "x", "platform": "linux", "data_source": "SIMULATED",
             "rack": "rack-z", "depends_on": [], "token_hash": "t", "last_seen": utcnow()}
        store.create_machine(m); machines.append(m)
    for m in machines:
        for _ in range(25):
            process_metric_sample(store, det, al, m, {**base, "cpu_percent": 30, "ram_percent": 40, "disk_percent": 40,
                                                       "temperature_c": 42.0, "fan_rpm": 4300})
    hot = {**base, "cpu_percent": 97, "ram_percent": 40, "disk_percent": 40, "temperature_c": 80.0, "fan_rpm": 5200,
           "top_cpu_processes": [{"name": "ffmpeg", "pid": 9, "cpu_percent": 90, "memory_percent": 5}]}
    for _ in range(3):
        process_metric_sample(store, det, al, machines[0], hot)
    inc = _investigate(store, det, "m0")
    assert inc["primary_category"] == "cpu_saturation"
    assert "ffmpeg" in inc["primary_cause"]


# ---------------------------------------------------------------- LLM tool calling
def test_groq_factory_uses_supported_completion_token_parameter():
    settings = _settings(groq_api_key="test-key", groq_model="openai/gpt-oss-120b")
    llm = default_llm_factory(settings)
    assert llm is not None
    assert llm.max_tokens is None
    assert llm.model_kwargs["max_completion_tokens"] == 500


class _FakeLLM:
    """Minimal stand-in for a tool-calling chat model."""
    def __init__(self, script): self.script, self.i = script, 0
    def bind_tools(self, tools): self.tools = tools; return self
    def invoke(self, messages):
        from langchain_core.messages import AIMessage
        out = self.script[self.i]; self.i += 1
        return AIMessage(content=out.get("content", ""), tool_calls=out.get("tool_calls", []))


def test_llm_tool_loop_pins_machine_and_rejects_unknown_tools():
    store, det, _, _ = _world("cooling_failure", "sim-db-01", 14)
    fake = _FakeLLM([
        {"tool_calls": [
            {"name": "get_rack_status", "args": {"machine_id": "sim-web-01"}, "id": "1"},   # must be pinned to target
            {"name": "drop_database", "args": {}, "id": "2"},                                 # not allow-listed
        ]},
        {"content": (
            '{"summary":"Rack-b cooling failure is suspected; inspect rack cooling.",'
            '"possible_cause":"Rack-level cooling failure",'
            '"category":"cooling_failure","confidence":0.93,'
            '"evidence_refs":["get_rack_status","find_similar_incidents"]}'
        )},
        {"content": (
            '{"summary":"Rack-b cooling failure is suspected; inspect rack cooling.",'
            '"possible_cause":"Rack-level cooling failure",'
            '"category":"cooling_failure","confidence":0.93,'
            '"evidence_refs":["get_rack_status","find_similar_incidents"]}'
        )},
    ])
    inc = _investigate(store, det, "sim-db-01", llm_factory=lambda s: fake)
    assert inc["planner"] == "llm_tool_calling"
    assert inc["analysis_method"] == "llm_tool_calling"
    assert inc["llm_narrative"].startswith("Rack-b cooling failure")
    by_tool = {c["tool"]: c for c in inc["tool_calls"]}
    assert by_tool["get_rack_status"]["planner"] == "llm_tool_calling"
    assert by_tool["drop_database"]["ok"] is False
    # grounding tools the LLM skipped are filled in deterministically
    assert by_tool["find_similar_incidents"]["planner"] == "workflow_required"
    assert inc["primary_category"] == "cooling_failure"
    assert inc["hypotheses"][0]["evidence"]


def test_llm_failure_falls_back_to_deterministic_planner():
    store, det, _, _ = _world("fan_failure", "sim-web-01", 10)
    def boom(settings): raise TimeoutError("groq down")
    inc = _investigate(store, det, "sim-web-01", llm_factory=boom)
    assert inc["planner"].startswith("deterministic_fallback")
    assert inc["primary_category"] == "fan_failure"


# ---------------------------------------------------------------- incident memory & dataset
def test_history_dataset_is_reproducible_and_complete():
    a, b = generate(seed=5), generate(seed=5)
    assert a == b and len(IncidentMemory().incidents) >= 200
    assert set(PROFILES) <= {i["category"] for i in IncidentMemory().incidents}
    assert set(PROFILES) <= set(RUNBOOKS)
    assert all(i["data_source"] == "SIMULATED" for i in a)


def test_similarity_prefers_matching_signature_and_handles_missing_sensors():
    mem = IncidentMemory()
    res = mem.find_similar({"temperature_c": 92, "cpu_percent": 88, "fan_rpm": 8800, "rack_peers_hot": 2}, k=5)
    assert res["category_votes"].get("cooling_failure", 0) > 0.8
    no_sensor = mem.find_similar({"cpu_percent": 95, "ram_percent": 40, "disk_percent": 40}, k=5)
    assert no_sensor["matches"] and "temp_high" not in no_sensor["query_tags"]
    assert signature_tags({"temperature_c": 90, "disk_io_errors": 5}) == ["io_errors", "temp_critical", "temp_high"]


def test_resolved_live_incidents_become_searchable_memory():
    store, det, _, _ = _world("disk_failing", "sim-worker-01", 10)
    inc = _investigate(store, det, "sim-worker-01")
    assert live_incidents_from_store(store) == []  # still OPEN: not yet knowledge
    store.update_incident(inc["incident_id"], {"status": "MITIGATED"})
    live = live_incidents_from_store(store)
    assert live and live[0]["source"] == "live"
    res = IncidentMemory(incidents=[], runbooks={}).find_similar(inc["symptoms"], k=3, extra=live)
    assert res["matches"][0]["source"] == "live" and res["matches"][0]["category"] == "disk_failing"


# ---------------------------------------------------------------- alerts
def test_thermal_alert_and_sensor_unavailable_never_alerts():
    store, al = MemoryStore(), AlertService()
    m = {"machine_id": "m1", "hostname": "h1", "data_source": "SIMULATED"}
    base = {"cpu_percent": 10, "ram_percent": 10, "disk_percent": 10}
    quiet = {"baseline_ready": False, "is_anomaly": False}
    al.evaluate_sample(store, m, {**base, "temperature_c": None}, quiet)
    assert store.list_alerts() == []
    al.evaluate_sample(store, m, {**base, "temperature_c": 91.0, "disk_io_errors": 12}, quiet)
    titles = [a["title"] for a in store.list_alerts()]
    assert any("Temperature" in t for t in titles) and any("Disk I/O errors" in t for t in titles)


def test_ml_alert_requires_two_consecutive_anomalous_samples():
    store, al = MemoryStore(), AlertService()
    m = {"machine_id": "m1", "hostname": "h1", "data_source": "SIMULATED"}
    s = {"cpu_percent": 20, "ram_percent": 20, "disk_percent": 20}
    anomalous = {"baseline_ready": True, "is_anomaly": True, "anomaly_score": 0.9, "max_abs_z": 6.0, "reasons": ["x"]}
    al.evaluate_sample(store, m, s, anomalous)
    assert store.list_alerts() == []
    al.evaluate_sample(store, m, s, anomalous)
    assert len(store.list_alerts()) == 1


def test_alert_grouping_collapses_rack_event_into_one_cluster():
    store, _, _, _ = _world("cooling_failure", "sim-db-01", 14)
    g = group_alerts(store)
    assert g["raw_alert_count"] >= 2 and g["cluster_count"] < g["raw_alert_count"]
    assert g["clusters"][0]["kind"] == "rack_thermal" and g["clusters"][0]["probable_origin"] == "rack-b cooling"
    assert set(g["clusters"][0]["machines"]) == {"sim-cache-01", "sim-db-01"}
    assert g["noise_reduction_pct"] > 0


def test_cascade_alerts_group_under_upstream_origin():
    store, _, _, _ = _world("cascading_db_slowdown", "sim-db-01", 6)
    kinds = {c["kind"]: c for c in group_alerts(store)["clusters"]}
    assert kinds["dependency_chain"]["probable_origin"] == "sim-db-01"


def test_grouped_alerts_endpoint():
    c = TestClient(create_app(_settings(), MemoryStore()))
    r = c.get("/api/v1/alerts/grouped", headers={"X-API-Key": "dash"})
    assert r.status_code == 200 and r.json()["clusters"] == []


# ---------------------------------------------------------------- safety & simulator honesty
def test_new_actions_are_catalogued_and_operator_approval_is_required():
    store = MemoryStore()
    machine = {"machine_id": "x", "hostname": "x", "data_source": "SIMULATED"}
    observe = SafetyEngine().evaluate(
        _settings("observe"), store, machine, "inspect_only", human_approved=True
    )
    assert not observe.allowed_to_execute
    for a in ("inspect_rack_cooling", "raise_alert"):
        d = SafetyEngine().evaluate(_settings("simulate"), store, machine, a)
        assert not d.allowed_to_execute and d.requires_human_approval and d.risk == "NONE"
        approved = SafetyEngine().evaluate(
            _settings("simulate"), store, machine, a, human_approved=True
        )
        assert approved.allowed_to_execute
    d = SafetyEngine().evaluate(_settings("observe"), store, machine, "migrate_workload")
    assert not d.allowed_to_execute and d.execution_mode == "DRY_RUN_ONLY"


def test_simulated_remediation_only_changes_faults_it_actually_addresses():
    store, det, al, sim = _world("cooling_failure", "sim-db-01", 3)
    safety, s = SafetyEngine(), _settings("simulate")
    r = sim.apply_remediation("sim-db-01", "raise_alert", s, store, safety, human_approved=True)
    assert r["executed"] and not r["effective"] and "sim-db-01" in sim.active_faults
    r = sim.apply_remediation("sim-db-01", "migrate_workload", s, store, safety, human_approved=True)
    assert r["fault_mitigated"] and "sim-db-01" in sim.active_faults  # heat source still there
    r = sim.apply_remediation("sim-db-01", "open_hardware_ticket", s, store, safety, human_approved=True)
    assert r["fault_cleared"] and "sim-db-01" not in sim.active_faults


def test_approving_a_notification_does_not_mark_incident_mitigated():
    store, det, al, sim = _world("fan_failure", "sim-web-01", 8)
    client = TestClient(create_app(_settings(), store))
    client.app.state.simulator = sim
    inc = client.post("/api/v1/incidents/analyze", json={"machine_id": "sim-web-01"}, headers={"X-API-Key": "dash"}).json()
    r = client.post(f"/api/v1/incidents/{inc['incident_id']}/approve-remediation",
                    json={"action_id": "raise_alert"}, headers={"X-API-Key": "dash"}).json()
    assert r["incident"]["status"] == "OPEN"
    r = client.post(f"/api/v1/incidents/{inc['incident_id']}/approve-remediation",
                    json={"action_id": "open_hardware_ticket"}, headers={"X-API-Key": "dash"}).json()
    assert r["incident"]["status"] == "MITIGATED"


# ---------------------------------------------------------------- startup
def test_dev_falls_back_to_memory_when_mongo_down_but_production_fails_loudly():
    dev = _settings()
    object.__setattr__(dev, "storage_backend", "mongo")
    object.__setattr__(dev, "mongodb_uri", "mongodb://127.0.0.1:1")
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert build_store(dev).kind == "memory"
    assert any("NON-PERSISTENT" in str(x.message) for x in w)
    prod = Settings("production", "127.0.0.1", 8000, "mongo", "mongodb://127.0.0.1:1", "x", "k", "e", "observe", False, 14, 45, 120)
    with pytest.raises(RuntimeError):
        build_store(prod)
