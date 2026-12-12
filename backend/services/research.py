"""Phase 6 Research Features:
1. Concept Drift Detection (Population Stability Index + two-sample mean shift)
2. Change-Point Detection (sliding-window mean-shift / CUSUM onset localization)
3. Explainable Feature Attribution (local deviation breakdown)
4. Uncertainty & Abstention Calibration (honest abstention when data quality/count is low)
"""
from __future__ import annotations

from typing import Any
import numpy as np

from ..ml.baseline import compute_machine_baseline, score_against_baseline

RESEARCH_METRICS = ("cpu_percent", "ram_percent", "disk_percent")


def detect_concept_drift(history: list[dict[str, Any]], min_total: int = 30) -> dict[str, Any]:
    """Compare earlier reference half vs recent half using PSI and standardized mean shift."""
    n = len(history)
    if n < min_total:
        return {
            "ready": False,
            "drift_detected": False,
            "reason": f"Need at least {min_total} samples for drift comparison (have {n}).",
            "metrics": {},
        }

    split = n // 2
    ref_rows = history[:split]
    cur_rows = history[split:]
    per_metric: dict[str, Any] = {}
    any_drift = False

    for metric in RESEARCH_METRICS:
        ref = np.asarray([float(r[metric]) for r in ref_rows if r.get(metric) is not None], dtype=float)
        cur = np.asarray([float(r[metric]) for r in cur_rows if r.get(metric) is not None], dtype=float)
        if len(ref) < 10 or len(cur) < 10:
            continue

        # 5-bin PSI with smoothing epsilon
        lo = float(min(ref.min(), cur.min()))
        hi = float(max(ref.max(), cur.max()))
        if hi - lo < 1e-3:
            psi = 0.0
        else:
            edges = np.linspace(lo, hi, 6)
            ref_hist, _ = np.histogram(ref, bins=edges)
            cur_hist, _ = np.histogram(cur, bins=edges)
            ref_p = (ref_hist + 0.5) / (len(ref) + 2.5)
            cur_p = (cur_hist + 0.5) / (len(cur) + 2.5)
            psi = float(np.sum((cur_p - ref_p) * np.log(cur_p / ref_p)))

        pooled_std = max(float(np.std(ref)), 1.0)
        shift_z = abs(float(np.mean(cur)) - float(np.mean(ref))) / pooled_std
        drifted = psi >= 0.25 or shift_z >= 1.75
        if drifted:
            any_drift = True
        per_metric[metric] = {
            "psi": round(psi, 4),
            "mean_shift_z": round(shift_z, 3),
            "reference_mean": round(float(np.mean(ref)), 2),
            "recent_mean": round(float(np.mean(cur)), 2),
            "drift_detected": drifted,
        }

    return {
        "ready": True,
        "drift_detected": any_drift,
        "recommendation": (
            "Distribution drift detected; consider recalibrating per-machine baseline."
            if any_drift
            else "Feature distributions remain stable relative to reference window."
        ),
        "metrics": per_metric,
    }


def detect_change_points(history: list[dict[str, Any]], window: int = 8) -> list[dict[str, Any]]:
    """Locate the strongest regime change-point per metric using adjacent window shift."""
    if len(history) < window * 2:
        return []
    findings: list[dict[str, Any]] = []
    for metric in RESEARCH_METRICS:
        vals = [float(r[metric]) for r in history if r.get(metric) is not None]
        if len(vals) < window * 2:
            continue
        arr = np.asarray(vals, dtype=float)
        best_score = 0.0
        best_idx = -1
        for i in range(window, len(arr) - window + 1):
            left = arr[i - window : i]
            right = arr[i : i + window]
            scale = max(float(np.std(left)), 1.5)
            score = abs(float(np.mean(right)) - float(np.mean(left))) / scale
            if score > best_score:
                best_score = score
                best_idx = i
        if best_score >= 2.5 and best_idx >= 0:
            ts = history[best_idx].get("timestamp")
            findings.append(
                {
                    "metric": metric,
                    "index": best_idx,
                    "timestamp": ts.isoformat() if hasattr(ts, "isoformat") else ts,
                    "before_mean": round(float(np.mean(arr[best_idx - window : best_idx])), 2),
                    "after_mean": round(float(np.mean(arr[best_idx : best_idx + window])), 2),
                    "shift_z": round(best_score, 3),
                }
            )
    findings.sort(key=lambda f: f["shift_z"], reverse=True)
    return findings


def analyze_research_insights(
    machine_id: str,
    history: list[dict[str, Any]],
    min_baseline_samples: int = 20,
) -> dict[str, Any]:
    """Bundle drift, change-point localization, attribution, and abstention metadata."""
    n = len(history)
    if n == 0:
        return {
            "machine_id": machine_id,
            "sample_count": 0,
            "abstention": True,
            "abstention_reason": "No metric samples received yet.",
            "drift": {"ready": False, "drift_detected": False, "metrics": {}},
            "change_points": [],
            "latest_attribution": {},
        }

    baseline = compute_machine_baseline(history[:-1] if n > min_baseline_samples else history, min_baseline_samples)
    latest_eval = score_against_baseline(history[-1], baseline)
    z_abs = {k: abs(v) for k, v in latest_eval["z_scores"].items()}
    total_z = sum(z_abs.values()) or 1.0
    attribution = {
        k: {"z_score": latest_eval["z_scores"][k], "share": round(v / total_z, 4)}
        for k, v in sorted(z_abs.items(), key=lambda kv: kv[1], reverse=True)
    }

    abstention = n < min_baseline_samples
    abstention_reason = (
        f"Collecting per-machine baseline ({n}/{min_baseline_samples} samples); ML confidence deferred."
        if abstention
        else None
    )

    return {
        "machine_id": machine_id,
        "sample_count": n,
        "abstention": abstention,
        "abstention_reason": abstention_reason,
        "drift": detect_concept_drift(history),
        "change_points": detect_change_points(history),
        "latest_attribution": attribution,
    }
