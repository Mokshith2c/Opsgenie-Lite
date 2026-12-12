"""Per-machine statistical baselines (pure functions, no I/O).

Computes rolling mean, std, median, MAD, and p95 per metric for each machine
so anomalies are judged relative to that specific machine's normal behaviour.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional, Sequence
import numpy as np

BASELINE_FEATURES = (
    "cpu_percent",
    "ram_percent",
    "disk_percent",
    "net_sent_per_sec",
    "net_recv_per_sec",
    "load_avg_1m",
    "temperature_c",  # skipped automatically when the sensor is unavailable
    "disk_io_errors",
)

DEFAULT_MIN_SAMPLES = 20
_STD_FLOOR = 1.0  # avoids exploding z-scores on near-constant series (e.g. disk %)
# Sensors with physical jitter (ambient swings, sensor resolution) need a wider noise floor
_STD_FLOORS = {"temperature_c": 2.5}


def compute_machine_baseline(
    history: list[dict[str, Any]],
    min_samples: int = DEFAULT_MIN_SAMPLES,
    feature_keys: Optional[Sequence[str]] = None,
    std_floor: Optional[float] = None,
) -> dict[str, Any]:
    """Build per-feature statistics from a machine's historical metric samples."""
    sample_count = len(history)
    features: dict[str, dict[str, float | int]] = {}
    keys = tuple(feature_keys) if feature_keys is not None else BASELINE_FEATURES
    default_floor = _STD_FLOOR if std_floor is None else float(std_floor)

    if history and len(keys) > 2:
        mat = np.array(
            [[np.nan if row.get(k) is None else float(row[k]) for k in keys] for row in history],
            dtype=float,
        )
        has_nan = np.isnan(mat)
        if not has_nan.any():
            medians = np.median(mat, axis=0)
            means = mat.mean(axis=0)
            stds = mat.std(axis=0)
            mads = np.median(np.abs(mat - medians), axis=0)
            p95s = np.percentile(mat, 95, axis=0)
            mins = mat.min(axis=0)
            maxs = mat.max(axis=0)
            for idx, feat in enumerate(keys):
                floor = _STD_FLOORS.get(feat, default_floor) if std_floor is None else default_floor
                features[feat] = {
                    "count": sample_count,
                    "mean": round(float(means[idx]), 4),
                    "std": round(max(float(stds[idx]), floor), 4),
                    "median": round(float(medians[idx]), 4),
                    "mad": round(max(float(mads[idx]) * 1.4826, floor), 4),
                    "p95": round(float(p95s[idx]), 4),
                    "min": round(float(mins[idx]), 4),
                    "max": round(float(maxs[idx]), 4),
                }
            return {
                "sample_count": sample_count,
                "min_samples": min_samples,
                "baseline_ready": sample_count >= min_samples,
                "std_floor": default_floor,
                "computed_at": datetime.now(timezone.utc),
                "features": features,
            }

    for feat in keys:
        vals = [row.get(feat) for row in history]
        clean = [float(v) for v in vals if v is not None]
        if not clean:
            continue
        arr = np.asarray(clean, dtype=float)
        median = float(np.median(arr))
        mad_raw = float(np.median(np.abs(arr - median)))
        floor = _STD_FLOORS.get(feat, default_floor) if std_floor is None else default_floor
        mad_scaled = max(mad_raw * 1.4826, floor)
        features[feat] = {
            "count": int(arr.size),
            "mean": round(float(arr.mean()), 4),
            "std": round(max(float(arr.std()), floor), 4),
            "median": round(median, 4),
            "mad": round(mad_scaled, 4),
            "p95": round(float(np.percentile(arr, 95)), 4),
            "min": round(float(arr.min()), 4),
            "max": round(float(arr.max()), 4),
        }

    return {
        "sample_count": sample_count,
        "min_samples": min_samples,
        "baseline_ready": sample_count >= min_samples,
        "std_floor": default_floor,
        "computed_at": datetime.now(timezone.utc),
        "features": features,
    }


def score_against_baseline(sample: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a single metric sample against a machine's statistical baseline."""
    ready = bool(baseline.get("baseline_ready"))
    feat_stats = baseline.get("features", {})
    default_floor = float(baseline.get("std_floor", _STD_FLOOR))
    z_scores: dict[str, float] = {}
    deviations: list[dict[str, Any]] = []

    for feat, stats in feat_stats.items():
        val = sample.get(feat)
        if val is None:
            continue
        val_f = float(val)
        # Blend std and robust MAD so occasional historical spikes don't mask real anomalies
        scale = max(float(stats.get("std", default_floor)), float(stats.get("mad", default_floor)))
        z = (val_f - float(stats["mean"])) / scale
        z_round = round(float(z), 3)
        z_scores[feat] = z_round
        if abs(z_round) >= 2.5:
            deviations.append(
                {
                    "feature": feat,
                    "value": round(val_f, 3),
                    "baseline_mean": stats["mean"],
                    "baseline_p95": stats["p95"],
                    "z_score": z_round,
                }
            )

    deviations.sort(key=lambda d: abs(d["z_score"]), reverse=True)
    max_z = max((abs(v) for v in z_scores.values()), default=0.0)
    return {
        "baseline_ready": ready,
        "z_scores": z_scores,
        "max_abs_z": round(max_z, 3),
        "deviating_features": deviations,
    }
