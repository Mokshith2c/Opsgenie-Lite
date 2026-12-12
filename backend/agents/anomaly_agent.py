"""Anomaly Agent: evaluates per-machine baseline + Isolation Forest deviation."""
from __future__ import annotations

from typing import Any


def run_anomaly_agent(state: dict[str, Any], ctx: dict[str, Any]) -> dict[str, Any]:
    mon = state.get("monitoring_report", {})
    trace = list(state.get("reasoning_trace", []))
    if not mon.get("found"):
        return {"anomaly_report": {"skipped": True}, "reasoning_trace": trace}

    latest = mon.get("latest_metric")
    history = mon.get("history", [])
    if not latest:
        report = {
            "is_anomaly": False,
            "detector_mode": "no_data",
            "baseline_ready": False,
            "anomaly_score": 0.0,
            "max_abs_z": 0.0,
            "feature_contributions": {},
            "reasons": ["No metric samples available yet"],
        }
        trace.append(
            {
                "agent": "anomaly",
                "status": "completed",
                "summary": "No metrics available; cannot evaluate statistical baseline.",
                "evidence": report["reasons"],
            }
        )
        return {"anomaly_report": report, "reasoning_trace": trace}

    detector = ctx["detector"]
    result = detector.evaluate(mon["machine_id"], latest, history)
    # Strip bulky full baseline dict from incident summary while keeping key metrics
    summary_report = {
        "is_anomaly": result["is_anomaly"],
        "detector_mode": result["detector_mode"],
        "baseline_ready": result["baseline_ready"],
        "sample_count": result["sample_count"],
        "anomaly_score": result["anomaly_score"],
        "raw_decision_score": result["raw_decision_score"],
        "z_scores": result["z_scores"],
        "max_abs_z": result["max_abs_z"],
        "feature_contributions": result["feature_contributions"],
        "reasons": result["reasons"],
    }
    top_contribs = list(result["feature_contributions"].items())[:3]
    evidence = [
        f"mode={result['detector_mode']}, baseline_ready={result['baseline_ready']}",
        f"is_anomaly={result['is_anomaly']}, anomaly_score={result['anomaly_score']}, max_abs_z={result['max_abs_z']}",
    ]
    if top_contribs:
        evidence.append("top_contributions=" + ", ".join(f"{k}:{v:.2f}" for k, v in top_contribs))

    trace.append(
        {
            "agent": "anomaly",
            "status": "completed",
            "summary": (
                f"Anomaly check ({result['detector_mode']}): "
                f"{'ANOMALY' if result['is_anomaly'] else 'normal'} "
                f"(risk={result['anomaly_score']:.2f}, max|z|={result['max_abs_z']:.2f})."
            ),
            "evidence": evidence,
        }
    )
    return {"anomaly_report": summary_report, "reasoning_trace": trace}
