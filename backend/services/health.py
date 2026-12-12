"""Transparent rule-based health scoring (pure functions, no I/O).
Phase 3 adds ML on top; these rules remain as the reliable fallback."""
from datetime import datetime, timezone
from typing import Any, Optional

# (warning, critical) thresholds in percent
THRESHOLDS = {"cpu_percent": (80, 95), "ram_percent": (85, 95), "disk_percent": (85, 95)}
# Hysteresis clear thresholds: an active alert clears only after dropping below this level.
HYSTERESIS_CLEAR = {"cpu_percent": 75.0, "ram_percent": 80.0, "disk_percent": 80.0}
# Hardware sensors: (warning, critical, label, unit). Absent sensors (None) are skipped, never guessed.
SENSOR_THRESHOLDS = {
    "temperature_c": (75, 85, "Temperature", "C"),
    "disk_io_errors": (3, 10, "Disk I/O errors", ""),
}
SENSOR_HYSTERESIS_CLEAR = {"temperature_c": 70.0, "disk_io_errors": 1.0}
NETWORK_THRESHOLDS = {"spike_ratio": 3.0, "crit_ratio": 6.0, "clear_ratio": 2.2}
PENALTY = {"WARNING": 15, "CRITICAL": 35}
LABELS = {"cpu_percent": "CPU", "ram_percent": "RAM", "disk_percent": "Disk"}


def resolve_machine_thresholds(machine: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Return effective (warn, crit, clear) thresholds for a machine, merging any overrides."""
    overrides = (machine or {}).get("thresholds") or {}
    metrics: dict[str, tuple[float, float, float]] = {}
    for key, (warn_def, crit_def) in THRESHOLDS.items():
        clear_def = HYSTERESIS_CLEAR[key]
        cfg = overrides.get(key) if isinstance(overrides, dict) else None
        if isinstance(cfg, dict):
            w = float(cfg.get("warn", warn_def))
            c = float(cfg.get("crit", crit_def))
            default_margin = warn_def - clear_def
            cl = float(cfg["clear"]) if cfg.get("clear") is not None else max(0.0, w - default_margin)
            metrics[key] = (w, c, min(cl, max(0.0, w - 0.1)))
        else:
            metrics[key] = (float(warn_def), float(crit_def), float(clear_def))

    sensors: dict[str, tuple[float, float, float, str, str]] = {}
    for key, (warn_def, crit_def, label, unit) in SENSOR_THRESHOLDS.items():
        clear_def = SENSOR_HYSTERESIS_CLEAR[key]
        cfg = overrides.get(key) if isinstance(overrides, dict) else None
        if isinstance(cfg, dict):
            w = float(cfg.get("warn", warn_def))
            c = float(cfg.get("crit", crit_def))
            default_margin = warn_def - clear_def
            cl = float(cfg["clear"]) if cfg.get("clear") is not None else max(0.0, w - default_margin)
            sensors[key] = (w, c, min(cl, max(0.0, w - 0.1)), label, unit)
        else:
            sensors[key] = (float(warn_def), float(crit_def), float(clear_def), label, unit)

    net = {
        "spike_ratio": float(overrides.get("network_spike_ratio") or NETWORK_THRESHOLDS["spike_ratio"])
        if isinstance(overrides, dict)
        else NETWORK_THRESHOLDS["spike_ratio"],
        "crit_ratio": float(overrides.get("network_crit_ratio") or NETWORK_THRESHOLDS["crit_ratio"])
        if isinstance(overrides, dict)
        else NETWORK_THRESHOLDS["crit_ratio"],
        "clear_ratio": float(overrides.get("network_clear_ratio") or NETWORK_THRESHOLDS["clear_ratio"])
        if isinstance(overrides, dict)
        else NETWORK_THRESHOLDS["clear_ratio"],
    }
    return {"metrics": metrics, "sensors": sensors, "network": net}


def score_metrics(sample: dict, machine: Optional[dict[str, Any]] = None) -> tuple[int, str, list[str]]:
    cfg = resolve_machine_thresholds(machine)
    score, reasons, worst = 100, [], "HEALTHY"
    for key, (warn, crit, _clear) in cfg["metrics"].items():
        v = sample.get(key)
        if v is None:
            continue
        if v >= crit:
            score -= PENALTY["CRITICAL"]; worst = "CRITICAL"
            reasons.append(f"{LABELS[key]} at {v:.1f}% (critical >= {crit:g}%)")
        elif v >= warn:
            score -= PENALTY["WARNING"]
            if worst != "CRITICAL":
                worst = "WARNING"
            reasons.append(f"{LABELS[key]} at {v:.1f}% (warning >= {warn:g}%)")
    for key, (warn, crit, _clear, label, unit) in cfg["sensors"].items():
        v = sample.get(key)
        if v is None:
            continue
        shown = f"{v:.1f}{unit}" if unit else f"{v:.0f}"
        if v >= crit:
            score -= PENALTY["CRITICAL"]; worst = "CRITICAL"
            reasons.append(f"{label} at {shown} (critical >= {crit:g})")
        elif v >= warn:
            score -= PENALTY["WARNING"]
            if worst != "CRITICAL":
                worst = "WARNING"
            reasons.append(f"{label} at {shown} (warning >= {warn:g})")
    return max(score, 0), worst, reasons


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def evaluate_health(latest: Optional[dict], last_seen: Optional[datetime],
                    stale_seconds: int, now: Optional[datetime] = None,
                    machine: Optional[dict[str, Any]] = None):
    """Returns (status, score, reasons). Never guesses when data is missing."""
    now = now or datetime.now(timezone.utc)
    if latest is None or last_seen is None:
        return "NO_DATA", None, ["No metrics received yet"]
    age = (now - _aware(last_seen)).total_seconds()
    if age > stale_seconds:
        return "OFFLINE", None, [f"No data for {int(age)}s (stale > {stale_seconds}s)"]
    score, status, reasons = score_metrics(latest, machine=machine)
    return status, score, reasons or ["All monitored metrics within thresholds"]


def score_static_thresholds(
    sample: dict[str, Any],
    machine: Optional[dict[str, Any]] = None,
    machine_id: str = "",
) -> dict[str, Any]:
    """Pure static-threshold anomaly detector with continuous threshold-ratio score for ROC-AUC."""
    cfg = resolve_machine_thresholds(machine)
    score, status, reasons = score_metrics(sample, machine=machine)

    max_ratio_score = 0.0
    for key, (warn, crit, _clear) in cfg["metrics"].items():
        v = sample.get(key)
        if v is None:
            continue
        vf = float(v)
        if vf < warn:
            r = 0.5 * (vf / max(warn, 1e-6))
        elif vf < crit:
            r = 0.5 + 0.35 * ((vf - warn) / max(crit - warn, 1e-6))
        else:
            r = min(1.0, 0.85 + 0.15 * min(1.0, (vf - crit) / max(crit * 0.25, 1.0)))
        max_ratio_score = max(max_ratio_score, r)

    for key, (warn, crit, _clear, _label, _unit) in cfg["sensors"].items():
        v = sample.get(key)
        if v is None:
            continue
        vf = float(v)
        if vf < warn:
            r = 0.5 * (vf / max(warn, 1e-6))
        elif vf < crit:
            r = 0.5 + 0.35 * ((vf - warn) / max(crit - warn, 1e-6))
        else:
            r = min(1.0, 0.85 + 0.15 * min(1.0, (vf - crit) / max(crit * 0.5, 1.0)))
        max_ratio_score = max(max_ratio_score, r)

    return {
        "machine_id": machine_id or (machine or {}).get("machine_id", ""),
        "detector_mode": "static_thresholds",
        "baseline_ready": True,
        "is_anomaly": status in ("WARNING", "CRITICAL"),
        "health_status": status,
        "health_score": score,
        "anomaly_score": round(float(max_ratio_score), 4),
        "reasons": reasons or ["All monitored metrics within static thresholds."],
    }
