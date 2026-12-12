"""Unified metric ingestion -> baseline -> Isolation Forest -> alert pipeline.

Used identically by real agents (POST /api/v1/metrics) and the Data-Center
Simulator so REAL and SIMULATED telemetry share one audited processing path
while strictly preserving `data_source`.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional, Sequence

from ..database.store import utcnow
from ..ml.baseline import compute_machine_baseline, score_against_baseline
from .health import score_metrics


def score_live_thresholds_and_baseline(
    sample: dict[str, Any],
    prior_history: list[dict[str, Any]],
    min_samples: int = 20,
    machine: Optional[dict[str, Any]] = None,
    machine_id: str = "",
    feature_keys: Optional[Sequence[str]] = None,
    std_floor: Optional[float] = None,
    has_physical_units: bool = True,
) -> dict[str, Any]:
    """Run the exact live detection logic: static thresholds + rolling baseline z-scores."""
    mid = machine_id or (machine or {}).get("machine_id", "")
    baseline = compute_machine_baseline(
        prior_history,
        min_samples,
        feature_keys=feature_keys,
        std_floor=std_floor,
    )
    baseline_result = score_against_baseline(sample, baseline)
    if has_physical_units:
        score, threshold_status, threshold_reasons = score_metrics(sample, machine=machine)
    else:
        score, threshold_status, threshold_reasons = 100, "HEALTHY", []

    reasons = list(threshold_reasons)
    if baseline_result["baseline_ready"]:
        reasons.extend(
            f"{item['feature']} differs from its recent baseline (z={item['z_score']:+.1f})."
            for item in baseline_result["deviating_features"][:3]
            if abs(item["z_score"]) >= 3.5
        )
        baseline_anomaly = baseline_result["max_abs_z"] >= 3.5
        anomaly_score = round(
            max((100 - score) / 100, min(1.0, baseline_result["max_abs_z"] / 8)), 4
        )
    else:
        baseline_anomaly = False
        anomaly_score = round((100 - score) / 100, 4)
        if not reasons:
            reasons = [
                f"Collecting baseline ({len(prior_history)}/{min_samples} samples); static thresholds OK."
            ]

    is_anomaly = threshold_status != "HEALTHY" or baseline_anomaly
    return {
        "machine_id": mid,
        "detector_mode": "thresholds+rolling_baseline",
        "baseline_ready": baseline_result["baseline_ready"],
        "sample_count": len(prior_history),
        "min_samples": min_samples,
        "is_anomaly": is_anomaly,
        "anomaly_score": anomaly_score,
        "raw_decision_score": None,
        "z_scores": baseline_result["z_scores"],
        "max_abs_z": baseline_result["max_abs_z"],
        "feature_contributions": {},
        "reasons": reasons or ["Metrics are within configured limits and recent baseline."],
        "baseline": baseline,
    }


def process_metric_sample(
    store: Any,
    detector: Any,
    alert_service: Any,
    machine: dict[str, Any],
    sample_data: dict[str, Any],
    live_hub: Any = None,
    now: Optional[datetime] = None,
) -> dict[str, Any]:
    now = now or utcnow()
    mid = machine["machine_id"]

    doc = dict(sample_data)
    doc["agent_reported_timestamp"] = sample_data.get("timestamp")
    doc["timestamp"] = now  # server time is authoritative
    doc["machine_id"] = mid
    doc["data_source"] = machine["data_source"]

    store.insert_metric(doc)
    store.touch_machine(mid, now)

    history = store.recent_metrics(mid, limit=200)
    prior_history = history[:-1]
    min_samples = int(getattr(detector, "min_samples", 20))
    anomaly_result = score_live_thresholds_and_baseline(
        doc, prior_history, min_samples=min_samples, machine=machine, machine_id=mid
    )
    baseline = anomaly_result["baseline"]
    store.upsert_baseline(mid, baseline)

    anomaly_record = {
        "machine_id": mid,
        "hostname": machine["hostname"],
        "data_source": machine["data_source"],
        "timestamp": now,
        "detector_mode": anomaly_result["detector_mode"],
        "baseline_ready": anomaly_result["baseline_ready"],
        "is_anomaly": anomaly_result["is_anomaly"],
        "anomaly_score": anomaly_result["anomaly_score"],
        "raw_decision_score": anomaly_result["raw_decision_score"],
        "max_abs_z": anomaly_result["max_abs_z"],
        "feature_contributions": anomaly_result["feature_contributions"],
        "reasons": anomaly_result["reasons"],
    }
    store.insert_anomaly(anomaly_record)

    alert_events = alert_service.evaluate_sample(
        store, machine, doc, anomaly_result, now=now, history=prior_history
    )

    if live_hub is not None:
        live_hub.broadcast_sync(
            "metric",
            {
                "machine_id": mid,
                "hostname": machine["hostname"],
                "data_source": machine["data_source"],
                "timestamp": now,
                "cpu_percent": doc["cpu_percent"],
                "ram_percent": doc["ram_percent"],
                "disk_percent": doc["disk_percent"],
                "is_anomaly": anomaly_result["is_anomaly"],
                "anomaly_score": anomaly_result["anomaly_score"],
            },
        )
        for al in alert_events["active"]:
            live_hub.broadcast_sync("alert", al)
        for al in alert_events["resolved"]:
            live_hub.broadcast_sync("alert", al)

    return {"anomaly": anomaly_record, "alerts": alert_events}
