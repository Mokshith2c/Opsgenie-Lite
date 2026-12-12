"""Short-horizon metric forecasting and breach-risk estimation (pure functions).

Uses damped linear trend + EWMA over recent history with residual-based
uncertainty intervals. Refuses to forecast when history < min_samples.
"""
from __future__ import annotations

import math
from typing import Any, Sequence
import numpy as np

from ..services.health import THRESHOLDS

FORECAST_METRICS = ("cpu_percent", "ram_percent", "disk_percent")
MIN_FORECAST_SAMPLES = 12


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _estimate_sample_interval_sec(history: list[dict[str, Any]], default: float = 5.0) -> float:
    ts_list = [r.get("timestamp") for r in history if r.get("timestamp") is not None]
    if len(ts_list) < 2:
        return default
    deltas = []
    for a, b in zip(ts_list[-15:], ts_list[-14:]):
        try:
            d = (b - a).total_seconds()
            if 0.5 <= d <= 300.0:
                deltas.append(d)
        except Exception:
            continue
    return float(np.median(deltas)) if deltas else default


def _forecast_series(
    values: np.ndarray,
    steps_ahead: Sequence[int],
    warn_thresh: float,
    crit_thresh: float,
) -> dict[str, Any]:
    n = len(values)
    x = np.arange(n, dtype=float)
    # Linear fit on recent window (last 40 samples max for responsiveness)
    w = min(n, 40)
    xw = x[-w:]
    yw = values[-w:]
    slope, intercept = np.polyfit(xw, yw, 1)
    # Damped trend to avoid runaway linear extrapolation
    damped_slope = float(slope) * 0.75

    # EWMA level anchor
    alpha = 0.35
    ewma = float(yw[0])
    residuals = []
    for val in yw[1:]:
        residuals.append(float(val) - ewma)
        ewma = alpha * float(val) + (1.0 - alpha) * ewma
    resid_std = max(float(np.std(residuals)) if residuals else 1.0, 0.75)

    horizons: list[dict[str, Any]] = []
    for step in steps_ahead:
        # Damping grows gently with horizon
        eff_step = float(step) / (1.0 + 0.004 * step)
        pred = float(np.clip(ewma + damped_slope * eff_step, 0.0, 100.0))
        uncertainty = resid_std * math.sqrt(max(1.0, eff_step / 4.0))
        lower = round(max(0.0, pred - 1.64 * uncertainty), 2)
        upper = round(min(100.0, pred + 1.64 * uncertainty), 2)
        z_warn = (pred - warn_thresh) / max(uncertainty, 0.5)
        breach_prob = round(float(min(0.99, max(0.01, _norm_cdf(z_warn)))), 3)
        horizons.append(
            {
                "steps_ahead": int(step),
                "predicted": round(pred, 2),
                "lower_90": lower,
                "upper_90": upper,
                "warning_breach_prob": breach_prob,
            }
        )

    slope_per_step = float(damped_slope)
    return {
        "current": round(float(values[-1]), 2),
        "ewma": round(ewma, 2),
        "slope_per_step": round(slope_per_step, 4),
        "residual_std": round(resid_std, 3),
        "warn_threshold": warn_thresh,
        "crit_threshold": crit_thresh,
        "horizons": horizons,
    }


def forecast_metrics(
    history: list[dict[str, Any]],
    horizons_minutes: Sequence[int] = (5, 15, 30),
    min_samples: int = MIN_FORECAST_SAMPLES,
) -> dict[str, Any]:
    """Forecast CPU, RAM, and Disk trajectories over configured minute horizons."""
    n = len(history)
    if n < min_samples:
        return {
            "ready": False,
            "sample_count": n,
            "min_samples": min_samples,
            "reason": f"Insufficient history ({n}/{min_samples} samples) for reliable forecasting.",
            "forecasts": {},
            "highest_breach_risk": 0.0,
        }

    interval_sec = _estimate_sample_interval_sec(history)
    steps_map = [max(1, int(round((m * 60.0) / interval_sec))) for m in horizons_minutes]

    forecasts: dict[str, Any] = {}
    highest_risk = 0.0
    warnings: list[str] = []

    for metric in FORECAST_METRICS:
        vals = [float(r[metric]) for r in history if r.get(metric) is not None]
        if len(vals) < min_samples:
            continue
        warn_t, crit_t = THRESHOLDS[metric]
        res = _forecast_series(np.asarray(vals, dtype=float), steps_map, warn_t, crit_t)
        for idx, m in enumerate(horizons_minutes):
            res["horizons"][idx]["horizon_minutes"] = int(m)
            prob = res["horizons"][idx]["warning_breach_prob"]
            if m <= 15:
                highest_risk = max(highest_risk, prob)
        if res["horizons"] and res["horizons"][min(1, len(res["horizons"]) - 1)]["warning_breach_prob"] >= 0.6:
            warnings.append(
                f"{metric} projected to approach/exceed {warn_t}% within 15m "
                f"(pred={res['horizons'][min(1, len(res['horizons']) - 1)]['predicted']}%)"
            )
        forecasts[metric] = res

    return {
        "ready": True,
        "sample_count": n,
        "estimated_interval_seconds": round(interval_sec, 2),
        "forecasts": forecasts,
        "highest_breach_risk": round(highest_risk, 3),
        "warnings": warnings,
    }
