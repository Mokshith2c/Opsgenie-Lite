from datetime import timedelta
import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from backend.config import Settings
from backend.database.store import MemoryStore, utcnow
from backend.main import create_app
from backend.ml.anomaly import IsolationForestDetector, PerMachineAnomalyDetector
from backend.ml.baseline import compute_machine_baseline
from backend.schemas.models import MachineThresholdsConfig, MetricThresholdConfig
from backend.services.alerts import AlertService
from backend.services.ingestion import process_metric_sample, score_live_thresholds_and_baseline


def _sample(cpu=20.0, ram=40.0, disk=50.0, net_s=10000.0, net_r=20000.0, ts=None):
    return {
        "timestamp": ts or utcnow(),
        "cpu_percent": cpu,
        "ram_percent": ram,
        "disk_percent": disk,
        "net_bytes_sent": 1000,
        "net_bytes_recv": 2000,
        "net_sent_per_sec": net_s,
        "net_recv_per_sec": net_r,
        "temperature_c": None,
    }


def test_baseline_and_isolation_forest_anomaly():
    t0 = utcnow()
    history = [_sample(cpu=20.0 + (i % 4), ram=40.0 + (i % 2), ts=t0 - timedelta(seconds=5 * (25 - i))) for i in range(25)]
    base = compute_machine_baseline(history, min_samples=20)
    assert base["baseline_ready"] is True
    assert 19.0 <= base["features"]["cpu_percent"]["mean"] <= 24.0

    det = PerMachineAnomalyDetector(min_samples=20)
    normal_res = det.evaluate("m1", _sample(cpu=21.0, ram=41.0, ts=t0), history)
    assert normal_res["detector_mode"] == "isolation_forest+baseline"
    assert normal_res["is_anomaly"] is False

    spike_res = det.evaluate("m1", _sample(cpu=96.0, ram=91.0, net_s=400000.0, ts=t0), history)
    assert spike_res["is_anomaly"] is True
    assert spike_res["anomaly_score"] >= 0.55
    assert spike_res["max_abs_z"] > 3.0


def test_alert_deduplication_and_auto_resolution():
    store = MemoryStore()
    machine = {"machine_id": "m-1", "hostname": "win-host", "data_source": "REAL"}
    store.create_machine({**machine, "os_name": "Windows 11", "platform": "windows", "token_hash": "x", "last_seen": None})
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService(resolve_after_clean=2)

    # Repeated high CPU opens 1 deduplicated alert with occurrence_count=3
    for _ in range(3):
        process_metric_sample(store, det, alerts, machine, _sample(cpu=97.0))
    open_alerts = store.list_alerts(status="OPEN", machine_id="m-1")
    cpu_alerts = [a for a in open_alerts if a["dedup_key"] == "threshold:cpu_percent"]
    assert len(cpu_alerts) == 1
    assert cpu_alerts[0]["occurrence_count"] == 3
    assert cpu_alerts[0]["severity"] == "CRITICAL"

    # Two consecutive clean samples auto-resolve the alert
    process_metric_sample(store, det, alerts, machine, _sample(cpu=18.0))
    process_metric_sample(store, det, alerts, machine, _sample(cpu=19.0))
    assert store.list_alerts(status="OPEN", machine_id="m-1") == []
    resolved = store.list_alerts(status="RESOLVED", machine_id="m-1")
    assert len(resolved) >= 1


def test_network_spike_opens_a_deduplicated_alert_after_baseline():
    store = MemoryStore()
    machine = {"machine_id": "m-net", "hostname": "net-host", "data_source": "SIMULATED"}
    store.create_machine({
        **machine, "os_name": "Simulated Linux", "platform": "simulated",
        "token_hash": "x", "last_seen": None,
    })
    detector = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()

    for i in range(12):
        process_metric_sample(
            store, detector, alerts, machine,
            _sample(net_s=10000, net_r=20000, ts=utcnow() + timedelta(seconds=i)),
        )
    for i in range(2):
        process_metric_sample(
            store, detector, alerts, machine,
            _sample(net_s=120000, net_r=20000, ts=utcnow() + timedelta(seconds=20 + i)),
        )

    network_alerts = [
        a for a in store.list_alerts(status="OPEN", machine_id="m-net")
        if a["dedup_key"] == "network:net_sent_per_sec"
    ]
    assert len(network_alerts) == 1
    assert network_alerts[0]["severity"] == "CRITICAL"
    assert network_alerts[0]["occurrence_count"] == 2


def test_isolation_forest_missing_features_excluded_and_median_imputed():
    t0 = utcnow()
    # Windows-like samples: temperature_c, load_avg_1m, disk_io_errors are always None
    history = [
        {
            "timestamp": t0 + timedelta(seconds=5 * i),
            "cpu_percent": 0.0 if i == 0 else 20.0 + (i % 4),
            "ram_percent": 45.0 + (i % 3),
            "disk_percent": 50.0,
            "net_sent_per_sec": 12000.0 + (i % 5) * 200.0,
            "net_recv_per_sec": 24000.0 + (i % 5) * 300.0,
            "load_avg_1m": None,
            "temperature_c": None,
            "disk_io_errors": None,
        }
        for i in range(25)
    ]

    iso = IsolationForestDetector(min_samples=20)
    # Intermittent gap on net_sent_per_sec (median is 12400.0, NOT 0.0)
    sample_gap = dict(history[-1], net_sent_per_sec=None)
    res = iso.evaluate("win-1", sample_gap, history)
    assert res["detector_mode"] == "isolation_forest"
    assert "temperature_c" in res["excluded_features"]
    assert "disk_io_errors" in res["excluded_features"]
    assert "load_avg_1m" in res["excluded_features"]
    assert "temperature_c" not in res["active_features"]
    assert "disk_io_errors" not in res["active_features"]
    assert res["imputed_features"] == ["net_sent_per_sec"]
    # Because net_sent_per_sec is imputed with training median (~12400), normal sample stays normal
    assert res["is_anomaly"] is False

    per_m = PerMachineAnomalyDetector(min_samples=20)
    pm_res = per_m.evaluate("win-1", sample_gap, history)
    assert pm_res["imputed_features"] == ["net_sent_per_sec"]
    assert "temperature_c" in pm_res["excluded_features"]


def test_isolation_forest_refits_when_available_feature_set_changes():
    t0 = utcnow()
    history = [_sample(cpu=22.0 + (i % 3), ram=40.0, ts=t0 + timedelta(seconds=5 * i)) for i in range(25)]
    det = IsolationForestDetector(min_samples=20, refit_every=100)
    first = det.evaluate("m-change", history[-1], history)
    assert "temperature_c" not in first["active_features"]

    # Sensor comes online consistently in subsequent samples
    for j in range(15):
        history.append(
            {
                **_sample(cpu=22.0 + (j % 3), ram=40.0, ts=t0 + timedelta(seconds=5 * (25 + j))),
                "temperature_c": 44.0 + (j % 2),
            }
        )
    second = det.evaluate("m-change", history[-1], history)
    assert "temperature_c" in second["active_features"]


def test_alert_hysteresis_prevents_flapping_and_holds_critical_in_warning_band():
    store = MemoryStore()
    machine = {"machine_id": "m-hys", "hostname": "hys-host", "data_source": "REAL"}
    store.create_machine({**machine, "os_name": "Windows 11", "platform": "windows", "token_hash": "x", "last_seen": None})
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService(resolve_after_clean=2)

    # 1. Critical trigger (>= 95%)
    process_metric_sample(store, det, alerts, machine, _sample(cpu=96.5))
    al = store.find_active_alert("m-hys", "threshold:cpu_percent")
    assert al is not None and al["severity"] == "CRITICAL"

    # 2. Falls into warning band (80 <= 85 < 95): stays CRITICAL and OPEN
    process_metric_sample(store, det, alerts, machine, _sample(cpu=85.0))
    al = store.find_active_alert("m-hys", "threshold:cpu_percent")
    assert al is not None and al["severity"] == "CRITICAL" and al["clean_streak"] == 0

    # 3. Drops into hysteresis hold band (75 <= 77 < 80) for 3 samples: stays OPEN, does not resolve
    for _ in range(3):
        process_metric_sample(store, det, alerts, machine, _sample(cpu=77.0))
    al = store.find_active_alert("m-hys", "threshold:cpu_percent")
    assert al is not None and al["status"] == "OPEN" and al["clean_streak"] == 0

    # 4. Oscillating around warn (82 -> 77 -> 82 -> 77) stays 1 alert without resolving
    for cpu in (82.0, 77.0, 82.0, 77.0):
        process_metric_sample(store, det, alerts, machine, _sample(cpu=cpu))
    assert len(store.list_alerts(status="OPEN", machine_id="m-hys")) == 1
    assert store.list_alerts(status="RESOLVED", machine_id="m-hys") == []

    # 5. Drops below clear (< 75%): 1st sample increments clean_streak, 2nd resolves
    process_metric_sample(store, det, alerts, machine, _sample(cpu=74.0))
    al = store.find_active_alert("m-hys", "threshold:cpu_percent")
    assert al is not None and al["clean_streak"] == 1
    process_metric_sample(store, det, alerts, machine, _sample(cpu=73.0))
    assert store.find_active_alert("m-hys", "threshold:cpu_percent") is None
    assert len(store.list_alerts(status="RESOLVED", machine_id="m-hys")) == 1


def test_per_machine_thresholds_and_schema_validation():
    with pytest.raises(ValidationError):
        MetricThresholdConfig(warn=80, crit=95, clear=80)  # clear must be < warn
    with pytest.raises(ValidationError):
        MetricThresholdConfig(warn=80, crit=95, clear=82)
    with pytest.raises(ValidationError):
        MetricThresholdConfig(warn=80, crit=75, clear=70)  # crit must be > warn
    with pytest.raises(ValidationError):
        MachineThresholdsConfig(network_spike_ratio=3.0, network_clear_ratio=3.2)

    settings = Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash", "enroll", "observe", False, 14, 45, 120)
    client = TestClient(create_app(settings, MemoryStore()))
    reg = client.post(
        "/api/v1/machines/register",
        json={
            "hostname": "custom-thresh",
            "os_name": "Windows 11",
            "platform": "windows",
            "thresholds": {"cpu_percent": {"warn": 60, "crit": 75, "clear": 55}},
        },
        headers={"X-Enrollment-Key": "enroll"},
    )
    assert reg.status_code == 200
    mid, tok = reg.json()["machine_id"], reg.json()["agent_token"]

    # 62% exceeds custom warn=60
    def _json_sample(cpu: float) -> dict:
        s = _sample(cpu=cpu)
        s["timestamp"] = s["timestamp"].isoformat()
        return s

    assert client.post("/api/v1/metrics", json=_json_sample(62.0), headers={"Authorization": f"Bearer {tok}"}).status_code == 202
    alerts = client.get(f"/api/v1/alerts?status=OPEN&machine_id={mid}", headers={"X-API-Key": "dash"}).json()
    assert alerts["count"] == 1 and alerts["alerts"][0]["severity"] == "WARNING"

    # 57% is in custom hold band [55, 60) -> stays OPEN
    client.post("/api/v1/metrics", json=_json_sample(57.0), headers={"Authorization": f"Bearer {tok}"})
    client.post("/api/v1/metrics", json=_json_sample(57.0), headers={"Authorization": f"Bearer {tok}"})
    assert client.get(f"/api/v1/alerts?status=OPEN&machine_id={mid}", headers={"X-API-Key": "dash"}).json()["count"] == 1

    # < 55% for 2 samples resolves
    client.post("/api/v1/metrics", json=_json_sample(52.0), headers={"Authorization": f"Bearer {tok}"})
    client.post("/api/v1/metrics", json=_json_sample(52.0), headers={"Authorization": f"Bearer {tok}"})
    assert client.get(f"/api/v1/alerts?status=OPEN&machine_id={mid}", headers={"X-API-Key": "dash"}).json()["count"] == 0

    # Invalid update rejected with 422
    bad = client.post(
        f"/api/v1/machines/{mid}/thresholds",
        json={"cpu_percent": {"warn": 70, "crit": 90, "clear": 75}},
        headers={"X-API-Key": "dash"},
    )
    assert bad.status_code == 422


def test_cold_start_safety_and_ingestion_evaluation_parity():
    store = MemoryStore()
    machine = {"machine_id": "m-cold", "hostname": "cold-host", "data_source": "REAL"}
    store.create_machine({**machine, "os_name": "Windows 11", "platform": "windows", "token_hash": "x", "last_seen": None})
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()
    t0 = utcnow()

    # Build 5 prior samples (cold start < 20), then spike net_s; baseline_ready must be False and not flag baseline anomaly
    for i in range(5):
        process_metric_sample(store, det, alerts, machine, _sample(cpu=20.0, net_s=10000.0), now=t0 + timedelta(seconds=i))

    probe = _sample(cpu=22.0, ram=42.0, net_s=500000.0)
    prior_before = store.recent_metrics("m-cold", limit=200)
    expected = score_live_thresholds_and_baseline(probe, prior_before, min_samples=20, machine=machine, machine_id="m-cold")
    ingested = process_metric_sample(store, det, alerts, machine, probe, now=t0 + timedelta(seconds=10))
    actual = ingested["anomaly"]

    assert expected["baseline_ready"] is False
    assert expected["is_anomaly"] is False
    assert expected["anomaly_score"] == 0.0  # cold-start max_abs_z does not inflate score
    assert actual["is_anomaly"] == expected["is_anomaly"]
    assert actual["anomaly_score"] == expected["anomaly_score"]
    assert actual["detector_mode"] == expected["detector_mode"]
    assert actual["baseline_ready"] == expected["baseline_ready"]
    assert actual["max_abs_z"] == expected["max_abs_z"]
    assert actual["reasons"] == expected["reasons"]
    # Network alert also stays suppressed during cold start (< 10 prior samples)
    assert store.list_alerts(status="OPEN", machine_id="m-cold") == []

    # After 20+ samples, verify exact parity when baseline IS ready too
    for i in range(16):
        process_metric_sample(store, det, alerts, machine, _sample(cpu=20.0 + (i % 2)), now=t0 + timedelta(seconds=20 + i))

    probe_hot = _sample(cpu=78.0, ram=42.0, net_s=10000.0)
    prior_ready = store.recent_metrics("m-cold", limit=200)
    expected_ready = score_live_thresholds_and_baseline(probe_hot, prior_ready, min_samples=20, machine=machine, machine_id="m-cold")
    ingested_ready = process_metric_sample(store, det, alerts, machine, probe_hot, now=t0 + timedelta(seconds=60))
    actual_ready = ingested_ready["anomaly"]

    assert expected_ready["baseline_ready"] is True
    assert actual_ready["is_anomaly"] == expected_ready["is_anomaly"]
    assert actual_ready["anomaly_score"] == expected_ready["anomaly_score"]
    assert actual_ready["max_abs_z"] == expected_ready["max_abs_z"]
    assert actual_ready["reasons"] == expected_ready["reasons"]
