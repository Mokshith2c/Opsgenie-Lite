"""Per-machine Isolation Forest + baseline anomaly detection.

Never pretends an ML model is trained when sample_count < min_samples:
falls back cleanly to rule-based scoring (or abstains in standalone ML mode)
until enough per-machine history exists.

Missing-feature handling:
- Features a machine never reports (or reports in <50% of training samples)
  are excluded from that machine's model rather than coerced to 0.0.
- Intermittent gaps on an otherwise-available feature are imputed with that
  feature's training median (never arbitrary 0.0), and recorded in metadata.
- If a machine's available feature set changes, the cached model is refitted.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Optional, Sequence
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

from .baseline import DEFAULT_MIN_SAMPLES, compute_machine_baseline, score_against_baseline
from ..services.health import score_metrics

BASE_ANOMALY_FEATURES: tuple[str, ...] = (
    "cpu_percent",
    "ram_percent",
    "disk_percent",
    "net_sent_per_sec",
    "net_recv_per_sec",
    "load_avg_1m",
    "temperature_c",
    "disk_io_errors",
)
DELTA_SOURCE_FEATURES: dict[str, str] = {
    "d_cpu_percent": "cpu_percent",
    "d_ram_percent": "ram_percent",
}


def available_features_for_history(
    history: Sequence[dict[str, Any]],
    candidate_features: Sequence[str] = BASE_ANOMALY_FEATURES,
    min_presence_ratio: float = 0.5,
    include_deltas: bool = True,
) -> tuple[list[str], list[str]]:
    """Return (active_features, excluded_features) observed in `history`."""
    if not history:
        return [], list(candidate_features)

    min_count = max(1, int(math.ceil(len(history) * min_presence_ratio)))
    active: list[str] = []
    excluded: list[str] = []
    for feat in candidate_features:
        count = sum(1 for row in history if row.get(feat) is not None)
        if count >= min_count:
            active.append(feat)
        else:
            excluded.append(feat)

    if include_deltas:
        for delta_name, src in DELTA_SOURCE_FEATURES.items():
            if src in active:
                active.append(delta_name)

    return active, excluded


def _compute_training_medians(
    history: Sequence[dict[str, Any]],
    base_features: Sequence[str],
) -> dict[str, float]:
    medians: dict[str, float] = {}
    for feat in base_features:
        vals = [float(row[feat]) for row in history if row.get(feat) is not None]
        medians[feat] = float(np.median(vals)) if vals else 0.0
    return medians


def _extract_feature_matrix(
    history: Sequence[dict[str, Any]],
    feature_names: Sequence[str],
    train_medians: dict[str, float],
) -> np.ndarray:
    """Convert chronological metric history into a numeric matrix without coercing None to 0.0."""
    rows: list[list[float]] = []
    last_seen: dict[str, float] = {}
    for row in history:
        vec: list[float] = []
        current_vals: dict[str, float] = {}
        for feat in feature_names:
            if feat in DELTA_SOURCE_FEATURES:
                src = DELTA_SOURCE_FEATURES[feat]
                cur = current_vals[src]
                prev = last_seen.get(src)
                vec.append(0.0 if prev is None else cur - prev)
            else:
                raw = row.get(feat)
                val = float(raw) if raw is not None else float(train_medians[feat])
                current_vals[feat] = val
                vec.append(val)
        for src in DELTA_SOURCE_FEATURES.values():
            if src in current_vals:
                last_seen[src] = current_vals[src]
        rows.append(vec)
    return np.asarray(rows, dtype=float)


def _extract_sample_vector(
    sample: dict[str, Any],
    prev_sample: Optional[dict[str, Any]],
    feature_names: Sequence[str],
    train_medians: dict[str, float],
) -> tuple[np.ndarray, list[str]]:
    """Extract a single feature row, imputing intermittent gaps from training medians."""
    vec: list[float] = []
    imputed: list[str] = []
    current_vals: dict[str, float] = {}

    for feat in feature_names:
        if feat in DELTA_SOURCE_FEATURES:
            src = DELTA_SOURCE_FEATURES[feat]
            if src in imputed or prev_sample is None or prev_sample.get(src) is None:
                vec.append(0.0)
            else:
                vec.append(current_vals[src] - float(prev_sample[src]))
        else:
            raw = sample.get(feat)
            if raw is None:
                val = float(train_medians[feat])
                imputed.append(feat)
            else:
                val = float(raw)
            current_vals[feat] = val
            vec.append(val)

    return np.asarray([vec], dtype=float), imputed


@dataclass
class _CachedModel:
    scaler: RobustScaler
    forest: IsolationForest
    baseline: dict[str, Any]
    trained_samples: int
    feature_names: tuple[str, ...]
    excluded_features: tuple[str, ...]
    train_medians: dict[str, float]


class IsolationForestDetector:
    """Standalone per-machine Isolation Forest detector with missing-feature handling."""

    def __init__(
        self,
        min_samples: int = DEFAULT_MIN_SAMPLES,
        refit_every: int = 50,
        contamination: float = 0.03,
        candidate_features: Sequence[str] = BASE_ANOMALY_FEATURES,
        include_deltas: bool = True,
        ref_window_size: int = 60,
    ) -> None:
        self.min_samples = min_samples
        self.refit_every = refit_every
        self.contamination = contamination
        self.candidate_features = tuple(candidate_features)
        self.include_deltas = include_deltas
        self.ref_window_size = max(min_samples, ref_window_size)
        self._models: dict[str, _CachedModel] = {}

    def invalidate(self, machine_id: str) -> None:
        self._models.pop(machine_id, None)

    def _fit_if_needed(
        self, machine_id: str, train_history: Sequence[dict[str, Any]]
    ) -> Optional[_CachedModel]:
        n = len(train_history)
        if n < self.min_samples:
            return None

        # Anchor model + baseline to the reference window (avoiding immediate self-poisoning on leaks)
        ref_window = train_history[: max(self.min_samples, min(n, self.ref_window_size))]
        recent_n = max(self.min_samples, min(n, 20))
        active_recent, excluded_recent = available_features_for_history(
            train_history[-recent_n:],
            candidate_features=self.candidate_features,
            include_deltas=self.include_deltas,
        )
        active_ref, excluded_ref = available_features_for_history(
            ref_window,
            candidate_features=self.candidate_features,
            include_deltas=self.include_deltas,
        )
        # If recent samples introduced or dropped a sensor consistently, refit on the recent window
        if tuple(active_recent) != tuple(active_ref):
            feature_window = train_history[-recent_n:]
            active_features, excluded_features = active_recent, excluded_recent
        else:
            feature_window = ref_window
            active_features, excluded_features = active_ref, excluded_ref
        if not active_features:
            return None

        feature_tuple = tuple(active_features)
        cached = self._models.get(machine_id)
        if (
            cached is not None
            and cached.feature_names == feature_tuple
            and (n - cached.trained_samples) < self.refit_every
        ):
            return cached

        base_feats = [f for f in active_features if f not in DELTA_SOURCE_FEATURES]
        train_medians = _compute_training_medians(feature_window, base_feats)
        X = _extract_feature_matrix(feature_window, active_features, train_medians)
        scaler = RobustScaler()
        Xs = scaler.fit_transform(X)
        forest = IsolationForest(
            n_estimators=100,
            contamination=self.contamination,
            random_state=42,
        )
        forest.fit(Xs)
        baseline = compute_machine_baseline(list(feature_window), self.min_samples)
        cached = _CachedModel(
            scaler=scaler,
            forest=forest,
            baseline=baseline,
            trained_samples=n,
            feature_names=feature_tuple,
            excluded_features=tuple(excluded_features),
            train_medians=train_medians,
        )
        self._models[machine_id] = cached
        return cached

    def evaluate(
        self,
        machine_id: str,
        sample: dict[str, Any],
        history: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Score `sample` strictly with Isolation Forest (abstains during cold start)."""
        prior = history[:-1] if history and history[-1] is sample else history
        train_slice = prior if len(prior) >= self.min_samples else history
        cached = self._fit_if_needed(machine_id, train_slice)

        if cached is None:
            return {
                "machine_id": machine_id,
                "detector_mode": "cold_start_abstention",
                "baseline_ready": False,
                "sample_count": len(history),
                "min_samples": self.min_samples,
                "is_anomaly": False,
                "anomaly_score": 0.0,
                "raw_decision_score": None,
                "active_features": [],
                "excluded_features": list(self.candidate_features),
                "imputed_features": [],
                "reasons": [
                    f"Collecting Isolation Forest training window ({len(history)}/{self.min_samples} samples)"
                ],
            }

        prev_sample = prior[-1] if prior else None
        vec, imputed = _extract_sample_vector(
            sample, prev_sample, cached.feature_names, cached.train_medians
        )
        base_feats = [f for f in cached.feature_names if f not in DELTA_SOURCE_FEATURES]
        if base_feats and len(imputed) >= len(base_feats):
            return {
                "machine_id": machine_id,
                "detector_mode": "isolation_forest",
                "baseline_ready": True,
                "sample_count": len(history),
                "min_samples": self.min_samples,
                "is_anomaly": False,
                "anomaly_score": 0.0,
                "raw_decision_score": None,
                "active_features": list(cached.feature_names),
                "excluded_features": list(cached.excluded_features),
                "imputed_features": imputed,
                "reasons": ["Abstaining: all active Isolation Forest features are missing in sample"],
            }

        vec_s = cached.scaler.transform(vec)
        raw_score = float(cached.forest.score_samples(vec_s)[0])
        raw_decision = raw_score - float(cached.forest.offset_)
        if_raw = float(min(1.0, max(0.0, -raw_score)))
        if_norm = float(min(1.0, max(0.0, (if_raw - 0.38) / 0.25)))
        pred = -1 if raw_decision < 0 else 1  # -1 anomaly, +1 normal
        is_anomaly = pred == -1

        return {
            "machine_id": machine_id,
            "detector_mode": "isolation_forest",
            "baseline_ready": True,
            "sample_count": len(history),
            "min_samples": self.min_samples,
            "is_anomaly": is_anomaly,
            "anomaly_score": round(if_norm, 4),
            "raw_decision_score": round(raw_decision, 4),
            "active_features": list(cached.feature_names),
            "excluded_features": list(cached.excluded_features),
            "imputed_features": imputed,
            "reasons": [
                f"Isolation Forest {'flagged outlier' if is_anomaly else 'within normal boundary'} "
                f"(score={if_norm:.2f}, decision={raw_decision:.3f})"
            ],
        }

    def evaluate_sequence_fast(
        self,
        machine_id: str,
        samples: Sequence[dict[str, Any]],
        split: int,
    ) -> tuple[list[dict[str, Any]], list[float]]:
        """Score `samples[split:]` chronologically with vectorized Isolation Forest passes.

        Measures true single-sample inference latency on a 50-sample probe while scoring
        large evaluation splits identically to `evaluate()` without sklearn per-row overhead.
        """
        import time

        eval_samples = samples[split:]
        if not eval_samples:
            return [], []

        train_slice = samples[:split]
        cached = self._fit_if_needed(machine_id, train_slice)
        if cached is None:
            results = []
            latencies = []
            hist = list(train_slice)
            for s in eval_samples:
                t0 = time.perf_counter()
                results.append(self.evaluate(machine_id, s, hist))
                latencies.append((time.perf_counter() - t0) * 1000.0)
                hist.append(s)
            return results, latencies

        # Probe true 1-row latency on up to 50 samples
        probe_n = min(50, len(eval_samples))
        latencies: list[float] = []
        for idx in range(probe_n):
            prev_s = samples[split + idx - 1] if (split + idx) > 0 else None
            t0 = time.perf_counter()
            vec, _ = _extract_sample_vector(
                eval_samples[idx], prev_s, cached.feature_names, cached.train_medians
            )
            vec_s = cached.scaler.transform(vec)
            _ = float(cached.forest.score_samples(vec_s)[0])
            latencies.append((time.perf_counter() - t0) * 1000.0)

        # Build feature matrix for all eval samples using previous sample for deltas
        base_feats = [f for f in cached.feature_names if f not in DELTA_SOURCE_FEATURES]
        rows: list[list[float]] = []
        imputed_counts: list[int] = []
        for idx, s in enumerate(eval_samples):
            prev_s = samples[split + idx - 1] if (split + idx) > 0 else None
            vec_row, imp = _extract_sample_vector(
                s, prev_s, cached.feature_names, cached.train_medians
            )
            rows.append(vec_row[0].tolist())
            imputed_counts.append(len(imp))

        X = np.asarray(rows, dtype=float)
        Xs = cached.scaler.transform(X)
        raw_scores = cached.forest.score_samples(Xs)
        offset = float(cached.forest.offset_)

        out: list[dict[str, Any]] = []
        for idx, raw_score_np in enumerate(raw_scores):
            if base_feats and imputed_counts[idx] >= len(base_feats):
                out.append({"is_anomaly": False, "anomaly_score": 0.0})
                continue
            raw_score = float(raw_score_np)
            raw_decision = raw_score - offset
            if_raw = float(min(1.0, max(0.0, -raw_score)))
            if_norm = float(min(1.0, max(0.0, (if_raw - 0.38) / 0.25)))
            out.append({"is_anomaly": raw_decision < 0.0, "anomaly_score": round(if_norm, 4)})
        return out, latencies


class PerMachineAnomalyDetector(IsolationForestDetector):
    """Maintains per-machine IsolationForest + reference baseline + rule fallback state."""

    def evaluate(
        self,
        machine_id: str,
        sample: dict[str, Any],
        history: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        """Score `sample` using per-machine baseline + Isolation Forest (or rule fallback)."""
        prior = list(history[:-1] if history and history[-1] is sample else history)
        train_slice = prior if len(prior) >= self.min_samples else list(history)
        cached = self._fit_if_needed(machine_id, train_slice)
        rule_score, rule_status, rule_reasons = score_metrics(sample)

        if cached is None:
            baseline = compute_machine_baseline(list(history), self.min_samples)
            base_eval = score_against_baseline(sample, baseline)
            is_anom = rule_status in ("WARNING", "CRITICAL")
            return {
                "machine_id": machine_id,
                "detector_mode": "rule_fallback",
                "baseline_ready": False,
                "sample_count": len(history),
                "min_samples": self.min_samples,
                "is_anomaly": is_anom,
                "anomaly_score": round((100 - rule_score) / 100.0, 4),
                "raw_decision_score": None,
                "z_scores": base_eval["z_scores"],
                "max_abs_z": base_eval["max_abs_z"],
                "feature_contributions": {},
                "active_features": [],
                "excluded_features": list(self.candidate_features),
                "imputed_features": [],
                "reasons": rule_reasons or [
                    f"Collecting baseline ({len(history)}/{self.min_samples} samples); rule thresholds OK"
                ],
                "baseline": baseline,
            }

        baseline = cached.baseline
        base_eval = score_against_baseline(sample, baseline)
        prev_sample = prior[-1] if prior else None

        vec, imputed = _extract_sample_vector(
            sample, prev_sample, cached.feature_names, cached.train_medians
        )
        vec_s = cached.scaler.transform(vec)
        raw_score = float(cached.forest.score_samples(vec_s)[0])
        raw_decision = raw_score - float(cached.forest.offset_)
        if_raw = float(min(1.0, max(0.0, -raw_score)))
        if_norm = float(min(1.0, max(0.0, (if_raw - 0.38) / 0.25)))
        z_norm = math.tanh(base_eval["max_abs_z"] / 5.0)
        risk_score = round(0.55 * if_norm + 0.45 * z_norm, 4)
        pred = -1 if raw_decision < 0 else 1  # -1 anomaly, +1 normal

        z_abs = {k: abs(v) for k, v in base_eval["z_scores"].items()}
        total_z = sum(z_abs.values()) or 1.0
        contributions = {
            k: round(v / total_z, 4)
            for k, v in sorted(z_abs.items(), key=lambda kv: kv[1], reverse=True)
        }

        reasons: list[str] = list(rule_reasons)
        for dev in base_eval["deviating_features"][:3]:
            reasons.append(
                f"{dev['feature']} at {dev['value']} deviates from baseline mean "
                f"{dev['baseline_mean']} (z={dev['z_score']:+.2f})"
            )

        ml_flagged = (pred == -1 or if_raw >= 0.60) and (
            base_eval["max_abs_z"] >= 3.2 or risk_score >= 0.72
        )
        z_flagged = base_eval["max_abs_z"] >= 4.0
        is_anomaly = bool(ml_flagged or z_flagged or rule_status in ("WARNING", "CRITICAL"))

        if ml_flagged and not reasons:
            reasons.append(
                f"Isolation Forest flagged multivariate anomaly (score={risk_score:.2f}, decision={raw_decision:.3f})"
            )
        elif not reasons:
            reasons.append("Within per-machine baseline and Isolation Forest normal boundary")

        return {
            "machine_id": machine_id,
            "detector_mode": "isolation_forest+baseline",
            "baseline_ready": True,
            "sample_count": len(history),
            "min_samples": self.min_samples,
            "is_anomaly": is_anomaly,
            "anomaly_score": risk_score,
            "raw_decision_score": round(raw_decision, 4),
            "z_scores": base_eval["z_scores"],
            "max_abs_z": base_eval["max_abs_z"],
            "feature_contributions": contributions,
            "active_features": list(cached.feature_names),
            "excluded_features": list(cached.excluded_features),
            "imputed_features": imputed,
            "reasons": reasons,
            "baseline": baseline,
        }
