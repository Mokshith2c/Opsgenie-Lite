"""Honest chronological evaluation of anomaly detection and forecasting.

Compares three separate detection approaches on identical datasets & labels:
1. static_thresholds: pure rule-based thresholds (`score_static_thresholds`)
2. thresholds_and_rolling_baseline: the LIVE ingestion detector (`score_live_thresholds_and_baseline`)
3. isolation_forest: standalone ML detector (`IsolationForestDetector`)

Never reports offline Isolation Forest metrics as live system performance.
"""
from __future__ import annotations

import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
import numpy as np
from sklearn.metrics import roc_auc_score

from ..services.health import score_static_thresholds
from ..services.ingestion import score_live_thresholds_and_baseline
from .anomaly import BASE_ANOMALY_FEATURES, IsolationForestDetector
from .datasets import (
    DEFAULT_EXTERNAL_DIR,
    DEFAULT_WINDOWS_FIXTURE,
    ROOT_DIR,
    load_nab_episodes,
    load_smd_episodes,
    load_synthetic_episodes,
    load_windows_telemetry_episodes,
    sha256_file,
)
from .eval_components import evaluate_forecast_calibration


def _git_commit() -> Optional[str]:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=str(ROOT_DIR),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2,
        ).strip()
        return out or None
    except Exception:
        return None


def _compute_classification_metrics(
    y_true: list[int],
    y_pred: list[int],
    y_score: list[float],
    latencies_ms: list[float],
    delay_steps: list[int],
    lead_steps: list[int],
    fault_episodes_total: int,
    fault_episodes_detected: int,
) -> dict[str, Any]:
    tp = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 1)
    fp = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 1)
    fn = sum(1 for t, p in zip(y_true, y_pred) if t == 1 and p == 0)
    tn = sum(1 for t, p in zip(y_true, y_pred) if t == 0 and p == 0)

    precision = tp / (tp + fp) if (tp + fp) else (1.0 if fn == 0 else 0.0)
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    acc = (tp + tn) / len(y_true) if y_true else 0.0
    roc_auc = float(roc_auc_score(y_true, y_score)) if len(set(y_true)) == 2 else None

    return {
        "applicable": True,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "accuracy": round(acc, 4),
        "false_positive_rate": round(fpr, 4),
        "roc_auc": round(roc_auc, 4) if roc_auc is not None else None,
        "confusion_matrix": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "inference_latency_ms": {
            "mean_ms": round(float(np.mean(latencies_ms)), 4) if latencies_ms else 0.0,
            "p95_ms": round(float(np.percentile(latencies_ms, 95)), 4) if latencies_ms else 0.0,
            "total_ms": round(float(np.sum(latencies_ms)), 3) if latencies_ms else 0.0,
        },
        "mean_detection_delay_steps": round(float(np.mean(delay_steps)), 2) if delay_steps else None,
        "mean_detection_lead_steps": round(float(np.mean(lead_steps)), 2) if lead_steps else 0.0,
        "fault_episodes_detected": fault_episodes_detected,
        "fault_episodes_total": fault_episodes_total,
    }


def evaluate_detector_on_episodes(
    detector_name: str,
    episodes: list[dict[str, Any]],
    min_samples: int = 20,
) -> dict[str, Any]:
    """Chronologically evaluate one named detector across `episodes`."""
    if not episodes:
        return {"applicable": False, "status": "no_episodes", "reason": "No evaluation episodes supplied."}

    has_physical = all(bool(ep.get("has_physical_units", True)) for ep in episodes)
    if detector_name == "static_thresholds" and not has_physical:
        return {
            "detector": detector_name,
            "is_live_detector": False,
            "applicable": False,
            "status": "not_applicable",
            "reason": (
                "Static physical thresholds (CPU/RAM/Disk %, Temp C, I/O errors) are not applicable "
                "to anonymized [0,1]-normalized features without physical unit semantics."
            ),
        }

    y_true: list[int] = []
    y_pred: list[int] = []
    y_score: list[float] = []
    y_confirmed: list[int] = []
    latencies_ms: list[float] = []
    delay_steps: list[int] = []
    lead_steps: list[int] = []
    per_episode: list[dict[str, Any]] = []
    fault_episodes_total = 0
    fault_episodes_detected = 0

    for ep in episodes:
        ep_id = ep["episode_id"]
        split = int(ep["train_split"])
        samples = ep["samples"]
        feature_keys = ep.get("feature_keys") or list(BASE_ANOMALY_FEATURES)
        std_floor = ep.get("std_floor")
        ep_physical = bool(ep.get("has_physical_units", True))

        iso_detector = (
            IsolationForestDetector(
                min_samples=min_samples,
                refit_every=1000,
                candidate_features=feature_keys,
                include_deltas=("cpu_percent" in feature_keys or "ram_percent" in feature_keys),
                ref_window_size=500 if split >= 500 else 60,
            )
            if detector_name == "isolation_forest"
            else None
        )

        # Chronological prefix: detector sees ONLY samples[:split] before scoring samples[split:]
        history = list(samples[:split])
        ep_true: list[int] = []
        ep_pred: list[int] = []
        ep_lat: list[float] = []
        first_true_idx: Optional[int] = None
        first_pred_after_true_idx: Optional[int] = None
        first_anom_pred_idx: Optional[int] = None
        first_crit_idx: Optional[int] = None

        if detector_name == "isolation_forest" and len(samples[split:]) > 500:
            assert iso_detector is not None
            seq_results, probe_latencies = iso_detector.evaluate_sequence_fast(ep_id, samples, split)
            latencies_ms.extend(probe_latencies)
            ep_lat.extend(probe_latencies)
            for idx, (sample, res) in enumerate(zip(samples[split:], seq_results)):
                truth = 1 if sample["label_is_anomaly"] else 0
                pred = 1 if res["is_anomaly"] else 0
                score = float(res["anomaly_score"])
                y_true.append(truth)
                y_pred.append(pred)
                y_score.append(score)
                ep_true.append(truth)
                ep_pred.append(pred)
                if truth == 1 and first_true_idx is None:
                    first_true_idx = idx
                if truth == 1 and pred == 1 and first_pred_after_true_idx is None:
                    first_pred_after_true_idx = idx
                if pred == 1 and truth == 1 and first_anom_pred_idx is None:
                    first_anom_pred_idx = idx
                if ep_physical and first_crit_idx is None:
                    cpu = sample.get("cpu_percent") or 0.0
                    ram = sample.get("ram_percent") or 0.0
                    disk = sample.get("disk_percent") or 0.0
                    if cpu >= 90 or ram >= 90 or disk >= 90:
                        first_crit_idx = idx
        else:
            for idx, sample in enumerate(samples[split:]):
                t0 = time.perf_counter()
                if detector_name == "static_thresholds":
                    res = score_static_thresholds(sample, machine_id=ep_id)
                elif detector_name == "thresholds_and_rolling_baseline":
                    res = score_live_thresholds_and_baseline(
                        sample,
                        history[-200:],
                        min_samples=min_samples,
                        machine_id=ep_id,
                        feature_keys=feature_keys,
                        std_floor=std_floor,
                        has_physical_units=ep_physical,
                    )
                elif detector_name == "isolation_forest":
                    assert iso_detector is not None
                    res = iso_detector.evaluate(ep_id, sample, history)
                else:
                    raise ValueError(f"Unknown detector_name '{detector_name}'")
                elapsed_ms = (time.perf_counter() - t0) * 1000.0

                truth = 1 if sample["label_is_anomaly"] else 0
                pred = 1 if res["is_anomaly"] else 0
                score = float(res["anomaly_score"])

                y_true.append(truth)
                y_pred.append(pred)
                y_score.append(score)
                latencies_ms.append(elapsed_ms)
                ep_true.append(truth)
                ep_pred.append(pred)
                ep_lat.append(elapsed_ms)

                if truth == 1 and first_true_idx is None:
                    first_true_idx = idx
                if truth == 1 and pred == 1 and first_pred_after_true_idx is None:
                    first_pred_after_true_idx = idx
                if pred == 1 and truth == 1 and first_anom_pred_idx is None:
                    first_anom_pred_idx = idx
                if ep_physical and first_crit_idx is None:
                    cpu = sample.get("cpu_percent") or 0.0
                    ram = sample.get("ram_percent") or 0.0
                    disk = sample.get("disk_percent") or 0.0
                    if cpu >= 90 or ram >= 90 or disk >= 90:
                        first_crit_idx = idx

                history.append(sample)

        y_confirmed.extend(
            1 if (ep_pred[i] == 1 and i > 0 and ep_pred[i - 1] == 1) else 0
            for i in range(len(ep_pred))
        )
        if first_true_idx is not None:
            fault_episodes_total += 1
            if first_pred_after_true_idx is not None:
                fault_episodes_detected += 1
                delay_steps.append(first_pred_after_true_idx - first_true_idx)
        if first_anom_pred_idx is not None and first_crit_idx is not None:
            lead_steps.append(max(0, first_crit_idx - first_anom_pred_idx))

        tp = sum(1 for t, p in zip(ep_true, ep_pred) if t == 1 and p == 1)
        fp = sum(1 for t, p in zip(ep_true, ep_pred) if t == 0 and p == 1)
        fn = sum(1 for t, p in zip(ep_true, ep_pred) if t == 1 and p == 0)
        tn = sum(1 for t, p in zip(ep_true, ep_pred) if t == 0 and p == 0)
        prec = tp / (tp + fp) if (tp + fp) else (1.0 if fn == 0 else 0.0)
        rec = tp / (tp + fn) if (tp + fn) else 1.0
        f1_ep = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        per_episode.append(
            {
                "episode_id": ep_id,
                "evaluated_samples": len(ep_true),
                "positives": sum(ep_true),
                "tp": tp,
                "fp": fp,
                "tn": tn,
                "fn": fn,
                "precision": round(prec, 3),
                "recall": round(rec, 3),
                "f1": round(f1_ep, 3),
                "fpr": round(fp / (fp + tn), 3) if (fp + tn) else 0.0,
                "mean_latency_ms": round(float(np.mean(ep_lat)), 4) if ep_lat else 0.0,
            }
        )

    summary = _compute_classification_metrics(
        y_true,
        y_pred,
        y_score,
        latencies_ms,
        delay_steps,
        lead_steps,
        fault_episodes_total,
        fault_episodes_detected,
    )

    ctp = sum(1 for t, p in zip(y_true, y_confirmed) if t == 1 and p == 1)
    cfp = sum(1 for t, p in zip(y_true, y_confirmed) if t == 0 and p == 1)
    cfn = sum(1 for t, p in zip(y_true, y_confirmed) if t == 1 and p == 0)
    ctn = sum(1 for t, p in zip(y_true, y_confirmed) if t == 0 and p == 0)
    cprec = ctp / (ctp + cfp) if (ctp + cfp) else 0.0
    crec = ctp / (ctp + cfn) if (ctp + cfn) else 0.0

    out = {
        "detector": detector_name,
        "is_live_detector": detector_name == "thresholds_and_rolling_baseline",
        "total_evaluated_samples": len(y_true),
        **summary,
        "with_2_sample_confirmation": {
            "rule": "alert only after 2 consecutive anomalous samples",
            "precision": round(cprec, 4),
            "recall": round(crec, 4),
            "f1": round((2 * cprec * crec / (cprec + crec)) if (cprec + crec) else 0.0, 4),
            "false_positive_rate": round(cfp / (cfp + ctn), 4) if (cfp + ctn) else 0.0,
            "confusion_matrix": {"tp": ctp, "fp": cfp, "tn": ctn, "fn": cfn},
        },
        "per_episode": per_episode,
    }
    if detector_name == "thresholds_and_rolling_baseline" and not has_physical:
        out["note"] = (
            "Static physical thresholds do not apply to anonymized [0,1] features; "
            "this result reflects the rolling-baseline z-score component only."
        )
    return out


def run_detector_comparison(
    episodes: list[dict[str, Any]],
    min_samples: int = 20,
) -> dict[str, Any]:
    """Compare all 3 detectors fairly on the exact same episodes and labels."""
    return {
        "live_detector": "thresholds_and_rolling_baseline",
        "total_evaluated_samples": sum(len(ep["samples"]) - int(ep["train_split"]) for ep in episodes),
        "total_positives": sum(
            sum(1 for s in ep["samples"][int(ep["train_split"]) :] if s["label_is_anomaly"])
            for ep in episodes
        ),
        "detectors": {
            name: evaluate_detector_on_episodes(name, episodes, min_samples=min_samples)
            for name in (
                "static_thresholds",
                "thresholds_and_rolling_baseline",
                "isolation_forest",
            )
        },
    }


def _evaluate_forecasting_basic(seed: int = 42) -> dict[str, Any]:
    cal = evaluate_forecast_calibration(seed=seed, step_horizons=(1, 6, 12))
    h1 = cal["by_horizon"].get("1_steps", {})
    return {
        "cpu_mae": h1.get("cpu_mae"),
        "cpu_rmse": h1.get("cpu_rmse"),
        "ram_mae": h1.get("ram_mae"),
        "ram_rmse": h1.get("ram_rmse"),
        "brier_score": cal.get("brier_score"),
        "breach_events": cal.get("breach_events"),
        "total_forecasts": cal.get("total_forecasts"),
        "observed_breach_frequency": cal.get("observed_breach_frequency"),
        "mean_predicted_breach_prob": cal.get("mean_predicted_breach_prob"),
        "calibration_bins": cal.get("calibration_bins"),
        "by_horizon": cal.get("by_horizon"),
    }


def evaluate_external_datasets(
    external_dir: Path = DEFAULT_EXTERNAL_DIR,
    windows_fixture_path: Path = DEFAULT_WINDOWS_FIXTURE,
    max_smd_test_samples: Optional[int] = None,
) -> dict[str, Any]:
    """Run fair 3-detector comparisons on available external datasets and Windows telemetry."""
    results: dict[str, Any] = {}

    smd_dir = external_dir / "smd"
    if (smd_dir / "train").exists():
        smd_eps = load_smd_episodes(smd_dir, max_test_samples=max_smd_test_samples)
        if smd_eps:
            results["smd"] = {
                "status": "evaluated",
                "data_source": "EXTERNAL_BENCHMARK",
                "episodes": len(smd_eps),
                **run_detector_comparison(smd_eps, min_samples=20),
            }
        else:
            results["smd"] = {"status": "empty", "reason": "No matching SMD train/test/test_label triples found."}
    else:
        results["smd"] = {
            "status": "not_fetched",
            "reason": "Run `python -m scripts.fetch_datasets` to download pinned SMD files into data/external/smd/.",
        }

    nab_dir = external_dir / "nab"
    if (nab_dir / "data").exists():
        nab_eps, skipped = load_nab_episodes(nab_dir, strict=False)
        if nab_eps:
            results["nab"] = {
                "status": "evaluated",
                "data_source": "EXTERNAL_BENCHMARK",
                "episodes": len(nab_eps),
                "skipped_incompatible": skipped,
                **run_detector_comparison(nab_eps, min_samples=20),
            }
        else:
            results["nab"] = {
                "status": "empty",
                "skipped_incompatible": skipped,
                "reason": "No compatible NAB CPU series found.",
            }
    else:
        results["nab"] = {
            "status": "not_fetched",
            "reason": "Run `python -m scripts.fetch_datasets` to download pinned NAB CPU series into data/external/nab/.",
        }

    if windows_fixture_path.exists():
        win_eps = load_windows_telemetry_episodes(windows_fixture_path)
        results["windows_telemetry"] = {
            "status": "evaluated",
            "data_source": "REAL",
            "episodes": len(win_eps),
            "available_features": win_eps[0]["metadata"]["available_features"] if win_eps else [],
            "unavailable_features": win_eps[0]["metadata"]["unavailable_features"] if win_eps else [],
            **run_detector_comparison(win_eps, min_samples=20),
        }
    else:
        results["windows_telemetry"] = {
            "status": "not_collected",
            "reason": "No recorded Windows stress telemetry fixture present yet.",
        }

    return results


def run_honest_evaluation(
    seed: int = 42,
    include_external: bool = False,
    external_dir: Path = DEFAULT_EXTERNAL_DIR,
    windows_fixture_path: Path = DEFAULT_WINDOWS_FIXTURE,
) -> dict[str, Any]:
    """Evaluate all three detectors fairly on the synthetic benchmark (and optionally external datasets).

    Top-level `anomaly_detection` reflects the LIVE detector (`thresholds_and_rolling_baseline`),
    never offline Isolation Forest metrics.
    """
    episodes = load_synthetic_episodes(seed=seed)
    comparison = run_detector_comparison(episodes, min_samples=20)
    live = comparison["detectors"]["thresholds_and_rolling_baseline"]
    forecast_summary = _evaluate_forecasting_basic(seed=seed)

    dataset_hashes = {
        "synthetic_benchmark_py": sha256_file(ROOT_DIR / "datasets" / "synthetic_benchmark.py"),
    }
    if windows_fixture_path.exists():
        dataset_hashes["windows_stress_fixture"] = sha256_file(windows_fixture_path)

    report: dict[str, Any] = {
        "data_source": "SIMULATED",
        "live_detector": "thresholds+rolling_baseline",
        "evaluation_protocol": (
            "Chronological train/test split (first 30 clean samples fit baseline/IsolationForest; "
            "remaining 50 samples per episode scored strictly out-of-sample across all 3 detectors)"
        ),
        "seed": seed,
        "provenance": {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "git_commit": _git_commit(),
            "seed": seed,
            "dataset_hashes": dataset_hashes,
        },
        "total_evaluated_samples": comparison["total_evaluated_samples"],
        # Live detector metrics only (never Isolation Forest)
        "anomaly_detection": {
            "detector": live["detector"],
            "is_live_detector": True,
            "precision": live["precision"],
            "recall": live["recall"],
            "f1": live["f1"],
            "accuracy": live["accuracy"],
            "false_positive_rate": live["false_positive_rate"],
            "roc_auc": live["roc_auc"],
            "confusion_matrix": live["confusion_matrix"],
            "inference_latency_ms": live["inference_latency_ms"],
            "mean_detection_delay_steps": live["mean_detection_delay_steps"],
            "mean_detection_lead_steps": live["mean_detection_lead_steps"],
        },
        "alerting_with_confirmation": live["with_2_sample_confirmation"],
        "detector_comparison": comparison["detectors"],
        "forecasting": forecast_summary,
        "per_scenario": live["per_episode"],
        "limitations": [
            "Primary synthetic benchmark uses data_source=SIMULATED episodes, not unlabelled production workloads.",
            "Live ingestion currently runs thresholds+rolling_baseline; Isolation Forest is evaluated offline side-by-side and not reported as live performance.",
            "Episodes 1-6 carry no temperature/fan/disk-error sensors (VM-like); episodes 7-9 add hardware sensors.",
            "Static physical thresholds are marked not applicable on anonymized [0,1]-normalized datasets such as SMD.",
        ],
    }
    if include_external:
        report["external_datasets"] = evaluate_external_datasets(
            external_dir=external_dir,
            windows_fixture_path=windows_fixture_path,
        )
    return report
