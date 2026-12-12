"""Phase 3 component evaluations:
1. Incident similarity search (leak-free held-out split + 65/35 weighting sweep)
2. LLM investigation layer & deterministic fallback (+ cached live Groq run)
3. Forecasting multi-horizon MAE/RMSE and breach-probability calibration
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence
import numpy as np

from datasets.generate_incident_history import generate as generate_incidents
from ..agents.root_cause_agent import HISTORY_ALIAS
from ..config import Settings, load_settings
from ..database.store import MemoryStore
from ..security.safety import SafetyEngine
from ..services.alerts import AlertService
from ..services.health import THRESHOLDS
from ..services.incident_memory import IncidentMemory
from ..simulation.datacenter import DataCenterSimulator
from ..workflows.incident_graph import run_incident_investigation
from ..agents.evidence_planner import LLM_TEMPERATURE
from .anomaly import PerMachineAnomalyDetector
from .datasets import ROOT_DIR, load_synthetic_episodes
from .predictor import FORECAST_METRICS, _forecast_series

DEFAULT_LLM_CACHE = ROOT_DIR / "datasets" / "llm_live_cache.json"


# ---------------------------------------------------------------------------
# 1. Incident similarity retrieval evaluation
# ---------------------------------------------------------------------------
def evaluate_incident_retrieval(
    test_seed: int = 9091,
    n_test: int = 90,
    k: int = 5,
    weights: Sequence[float] = (1.0, 0.80, 0.65, 0.50, 0.35, 0.0),
) -> dict[str, Any]:
    """Evaluate IncidentMemory retrieval without leakage using an independent held-out seed."""
    memory = IncidentMemory()  # 240 seed incidents from datasets/historical_incidents.json (seed=2026)
    ref_ids = {inc["incident_id"] for inc in memory.incidents}

    heldout_raw = generate_incidents(n=n_test, seed=test_seed)
    heldout: list[dict[str, Any]] = []
    for idx, inc in enumerate(heldout_raw):
        item = dict(inc)
        item["incident_id"] = f"heldout-{idx + 1:04d}"
        heldout.append(item)

    exclude_ids = {inc["incident_id"] for inc in heldout}
    assert not (ref_ids & exclude_ids), "Test incident IDs leaked into reference memory"

    sweep: list[dict[str, Any]] = []
    for w_jac in weights:
        top1_hits = 0
        top3_hits = 0
        topk_hits = 0
        vote_top1_hits = 0
        rr_sum = 0.0

        for q in heldout:
            res = memory.find_similar(
                q["symptoms"],
                k=k,
                exclude_ids=exclude_ids,
                jaccard_weight=w_jac,
            )
            matches = res["matches"]
            truth = q["category"]
            cats = [m["category"] for m in matches]
            if cats and cats[0] == truth:
                top1_hits += 1
            if truth in cats[:3]:
                top3_hits += 1
            if truth in cats[:k]:
                topk_hits += 1
            top_vote = next(iter(res["category_votes"]), None)
            if top_vote == truth:
                vote_top1_hits += 1
            rank = next((i + 1 for i, c in enumerate(cats) if c == truth), None)
            if rank is not None:
                rr_sum += 1.0 / rank

        n = len(heldout)
        sweep.append(
            {
                "jaccard_weight": round(w_jac, 2),
                "numeric_weight": round(1.0 - w_jac, 2),
                "is_current_config": abs(w_jac - 0.65) < 1e-6,
                "top_1_accuracy": round(top1_hits / n, 4),
                "top_3_hit_rate": round(top3_hits / n, 4),
                f"top_{k}_hit_rate": round(topk_hits / n, 4),
                "vote_top_1_accuracy": round(vote_top1_hits / n, 4),
                "mrr": round(rr_sum / n, 4),
            }
        )

    current = next(row for row in sweep if row["is_current_config"])
    best_by_top1 = max(sweep, key=lambda r: (r["top_1_accuracy"], r["mrr"]))
    return {
        "reference_corpus_size": len(memory.incidents),
        "reference_seed": 2026,
        "heldout_corpus_size": len(heldout),
        "heldout_seed": test_seed,
        "leakage_guard": "Separate RNG seed (9091 vs 2026) + disjoint IDs + exclude_ids enforcement",
        "k": k,
        "current_65_35": current,
        "best_in_sweep": best_by_top1,
        "weighting_sweep": sweep,
    }


# ---------------------------------------------------------------------------
# 2. Forecasting MAE & breach probability calibration
# ---------------------------------------------------------------------------
def evaluate_forecast_calibration(
    seed: int = 42,
    step_horizons: Sequence[int] = (1, 6, 12),
) -> dict[str, Any]:
    """Evaluate aligned multi-horizon MAE/RMSE and warning-breach probability calibration."""
    episodes = load_synthetic_episodes(seed=seed)

    per_horizon: dict[str, dict[str, Any]] = {}
    all_probs: list[float] = []
    all_breaches: list[int] = []

    for h in step_horizons:
        errs: dict[str, list[float]] = {m: [] for m in FORECAST_METRICS}
        h_probs: list[float] = []
        h_breaches: list[int] = []

        for ep in episodes:
            split = int(ep["train_split"])
            samples = ep["samples"]
            history = list(samples[:split])
            eval_slice = samples[split:]

            for idx, sample in enumerate(eval_slice):
                target_idx = split + idx + h
                if target_idx < len(samples) and len(history) >= 12:
                    target = samples[target_idx]
                    for metric in FORECAST_METRICS:
                        vals = [float(r[metric]) for r in history if r.get(metric) is not None]
                        if len(vals) < 12 or target.get(metric) is None:
                            continue
                        warn_t, crit_t = THRESHOLDS[metric]
                        fc = _forecast_series(np.asarray(vals, dtype=float), (h,), warn_t, crit_t)
                        row = fc["horizons"][0]
                        actual = float(target[metric])
                        errs[metric].append(abs(row["predicted"] - actual))
                        prob = float(row["warning_breach_prob"])
                        breached = 1 if actual >= warn_t else 0
                        h_probs.append(prob)
                        h_breaches.append(breached)
                        all_probs.append(prob)
                        all_breaches.append(breached)
                history.append(sample)

        brier = (
            float(np.mean([(p - y) ** 2 for p, y in zip(h_probs, h_breaches)]))
            if h_probs
            else None
        )
        per_horizon[f"{h}_steps"] = {
            "steps_ahead": h,
            "approx_seconds_ahead": int(round(h * 5)),
            "cpu_mae": round(float(np.mean(errs["cpu_percent"])), 3) if errs["cpu_percent"] else None,
            "cpu_rmse": round(float(np.sqrt(np.mean(np.square(errs["cpu_percent"])))), 3) if errs["cpu_percent"] else None,
            "ram_mae": round(float(np.mean(errs["ram_percent"])), 3) if errs["ram_percent"] else None,
            "ram_rmse": round(float(np.sqrt(np.mean(np.square(errs["ram_percent"])))), 3) if errs["ram_percent"] else None,
            "disk_mae": round(float(np.mean(errs["disk_percent"])), 3) if errs["disk_percent"] else None,
            "forecast_count": len(h_probs),
            "breach_events": int(sum(h_breaches)),
            "observed_breach_frequency": round(float(np.mean(h_breaches)), 4) if h_breaches else None,
            "mean_predicted_breach_prob": round(float(np.mean(h_probs)), 4) if h_probs else None,
            "brier_score": round(brier, 4) if brier is not None else None,
        }

    bins = [(0.0, 0.2), (0.2, 0.5), (0.5, 0.8), (0.8, 1.01)]
    cal_bins = []
    for lo, hi in bins:
        idx_in = [i for i, p in enumerate(all_probs) if lo <= p < hi]
        if not idx_in:
            cal_bins.append(
                {
                    "range": f"[{lo:.1f}, {min(1.0, hi):.1f}]",
                    "count": 0,
                    "breach_events": 0,
                    "mean_predicted_prob": None,
                    "empirical_breach_rate": None,
                }
            )
            continue
        ps = [all_probs[i] for i in idx_in]
        ys = [all_breaches[i] for i in idx_in]
        cal_bins.append(
            {
                "range": f"[{lo:.1f}, {min(1.0, hi):.1f}]",
                "count": len(idx_in),
                "breach_events": int(sum(ys)),
                "mean_predicted_prob": round(float(np.mean(ps)), 4),
                "empirical_breach_rate": round(float(np.mean(ys)), 4),
            }
        )

    overall_brier = (
        float(np.mean([(p - y) ** 2 for p, y in zip(all_probs, all_breaches)]))
        if all_probs
        else None
    )
    return {
        "seed": seed,
        "total_forecasts": len(all_probs),
        "breach_events": int(sum(all_breaches)),
        "brier_score": round(overall_brier, 4) if overall_brier is not None else None,
        "observed_breach_frequency": round(float(np.mean(all_breaches)), 4) if all_breaches else None,
        "mean_predicted_breach_prob": round(float(np.mean(all_probs)), 4) if all_probs else None,
        "calibration_bins": cal_bins,
        "by_horizon": per_horizon,
    }


# ---------------------------------------------------------------------------
# 3. LLM investigation layer & deterministic fallback evaluation
# ---------------------------------------------------------------------------
SCENARIO_CASES: list[tuple[Optional[str], str, int, tuple[str, ...]]] = [
    ("cooling_failure", "sim-db-01", 16, ("cooling_failure",)),
    ("fan_failure", "sim-web-01", 10, ("fan_failure",)),
    ("disk_failing", "sim-worker-01", 10, ("disk_failing",)),
    ("cpu_saturation", "sim-api-01", 6, ("cpu_saturation",)),
    ("memory_leak", "sim-cache-01", 12, ("memory_pressure", "memory_leak")),
    ("disk_pressure", "sim-worker-01", 12, ("disk_pressure",)),
    ("network_congestion", "sim-web-01", 6, ("network_congestion",)),
    ("cascading_db_slowdown", "sim-db-01", 6, ("cascading_db_slowdown",)),
    (None, "sim-web-01", 0, ("healthy",)),
]


def _build_scenario_world(fault: Optional[str], target: str, ticks: int, seed: int = 7):
    store = MemoryStore()
    det = PerMachineAnomalyDetector(min_samples=20)
    alerts = AlertService()
    sim = DataCenterSimulator(seed=seed)
    sim.step(store, det, alerts, steps=25)
    if fault:
        sim.inject_fault(target, fault, 1.0)
        sim.step(store, det, alerts, steps=ticks)
    return store, det


def _offline_settings() -> Settings:
    return Settings(
        "development", "127.0.0.1", 8000, "memory", "", "", "dash", "enroll", "simulate", False, 14, 45, 120,
        groq_api_key="",
    )


def _category_matches(predicted: str, expected: tuple[str, ...]) -> bool:
    if predicted in expected:
        return True
    alias = HISTORY_ALIAS.get(predicted)
    return alias in expected if alias else False


def run_validation_logic_tests() -> dict[str, Any]:
    """Mocked cases verifying evidence validation and fallback logic (NOT LLM accuracy)."""
    from langchain_core.messages import AIMessage

    class _FakeLLM:
        def __init__(self, script):
            self.script = script
            self.i = 0

        def bind_tools(self, _tools):
            return self

        def invoke(self, _messages):
            out = self.script[min(self.i, len(self.script) - 1)]
            self.i += 1
            return AIMessage(content=out.get("content", ""), tool_calls=out.get("tool_calls", []))

    store, det = _build_scenario_world("cooling_failure", "sim-db-01", 14)
    settings = _offline_settings()
    safety = SafetyEngine()

    cases = []
    # 1. Valid grounded response
    valid_fake = _FakeLLM([
        {"tool_calls": [{"name": "get_rack_status", "args": {}, "id": "1"}]},
        {"content": '{"summary":"Rack cooling failure","possible_cause":"Rack cooling failure","category":"cooling_failure","confidence":0.9,"evidence_refs":["get_rack_status","find_similar_incidents"]}'},
        {"content": '{"summary":"Rack cooling failure","possible_cause":"Rack cooling failure","category":"cooling_failure","confidence":0.9,"evidence_refs":["get_rack_status","find_similar_incidents"]}'},
    ])
    r1 = run_incident_investigation(store, settings, det, safety, "sim-db-01", llm_factory=lambda _s: valid_fake)
    cases.append({"case": "valid_grounded_json", "passed": r1["primary_category"] == "cooling_failure" and r1["analysis_error"] is None})

    # 2. Un-called tool reference rejected
    uncalled_fake = _FakeLLM([
        {"content": '{"summary":"Cool","possible_cause":"Rack cooling failure","category":"cooling_failure","confidence":0.9,"evidence_refs":["get_rack_status"]}'},
        {"content": '{"summary":"Cool","possible_cause":"Rack cooling failure","category":"cooling_failure","confidence":0.9,"evidence_refs":["get_rack_status"]}'},
    ])
    r2 = run_incident_investigation(store, settings, det, safety, "sim-db-01", llm_factory=lambda _s: uncalled_fake)
    cases.append({"case": "hallucinated_tool_ref_rejected", "passed": r2["primary_category"] == "unknown" and r2["analysis_error"] is not None})

    # 3. Malformed non-JSON rejected
    bad_json = _FakeLLM([{"content": "Not JSON"}, {"content": "Not JSON"}])
    r3 = run_incident_investigation(store, settings, det, safety, "sim-db-01", llm_factory=lambda _s: bad_json)
    cases.append({"case": "malformed_json_rejected", "passed": r3["primary_category"] == "unknown" and r3["analysis_error"] is not None})

    # 4. API failure triggers deterministic fallback
    def _boom(_s):
        raise RuntimeError("429 Rate limit reached")

    r4 = run_incident_investigation(store, settings, det, safety, "sim-db-01", llm_factory=_boom)
    cases.append({
        "case": "api_rate_limit_triggers_fallback",
        "passed": r4["analysis_method"] == "deterministic_fallback" and r4["primary_category"] == "cooling_failure",
    })

    return {
        "label": "validation_logic_tests (mocked; NOT a measure of real LLM accuracy)",
        "total_cases": len(cases),
        "passed_cases": sum(1 for c in cases if c["passed"]),
        "cases": cases,
    }


def evaluate_investigation_layer(
    run_live_llm: bool = False,
    cache_path: Path = DEFAULT_LLM_CACHE,
) -> dict[str, Any]:
    """Evaluate deterministic fallback, mocked validation logic, and (optionally/cached) live LLM."""
    settings_off = _offline_settings()
    safety = SafetyEngine()

    # 1. Deterministic fallback across all 9 scenarios
    det_rows: list[dict[str, Any]] = []
    for fault, target, ticks, expected in SCENARIO_CASES:
        store, det = _build_scenario_world(fault, target, ticks)
        inc = run_incident_investigation(store, settings_off, det, safety, target)
        matched = _category_matches(inc["primary_category"], expected)
        det_rows.append(
            {
                "scenario": fault or "healthy",
                "target": target,
                "expected": list(expected),
                "predicted": inc["primary_category"],
                "matched": matched,
                "analysis_method": inc["analysis_method"],
            }
        )

    det_acc = sum(1 for r in det_rows if r["matched"]) / len(det_rows)
    validation_tests = run_validation_logic_tests()

    # 2. Live LLM (only called when run_live_llm=True; otherwise loaded from cache if present)
    live_summary: dict[str, Any]
    if run_live_llm:
        live_settings = load_settings()
        if not live_settings.groq_api_key:
            live_summary = {"status": "skipped", "reason": "GROQ_API_KEY is not set."}
        else:
            live_rows: list[dict[str, Any]] = []
            for fault, target, ticks, expected in SCENARIO_CASES:
                store, det = _build_scenario_world(fault, target, ticks)
                inc = run_incident_investigation(store, live_settings, det, safety, target)
                fallback_triggered = inc["analysis_method"] == "deterministic_fallback"
                validation_failed = (
                    inc["analysis_method"] == "llm_tool_calling"
                    and inc.get("analysis_error") is not None
                )
                matched = _category_matches(inc["primary_category"], expected)
                live_rows.append(
                    {
                        "scenario": fault or "healthy",
                        "target": target,
                        "expected": list(expected),
                        "predicted": inc["primary_category"],
                        "matched": matched,
                        "analysis_method": inc["analysis_method"],
                        "fallback_triggered": fallback_triggered,
                        "evidence_validation_failed": validation_failed,
                        "analysis_error": inc.get("analysis_error"),
                        "confidence": inc.get("confidence"),
                        "llm_narrative": inc.get("llm_narrative"),
                        "tools_used": [c["tool"] for c in inc.get("tool_calls", [])],
                    }
                )
            cache_payload = {
                "provider": live_settings.llm_provider,
                "model": live_settings.groq_model,
                "temperature": LLM_TEMPERATURE,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "scenarios": live_rows,
            }
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(cache_payload, indent=2), encoding="utf-8")
            live_summary = _summarize_live_cache(cache_payload)
    elif cache_path.exists():
        cache_payload = json.loads(cache_path.read_text(encoding="utf-8"))
        live_summary = _summarize_live_cache(cache_payload)
    else:
        live_summary = {
            "status": "not_run",
            "reason": "Run `python -m scripts.run_evaluation --live-llm` to evaluate and cache live Groq responses.",
        }

    return {
        "deterministic_fallback": {
            "total_scenarios": len(det_rows),
            "root_cause_match_rate": round(det_acc, 4),
            "matches": sum(1 for r in det_rows if r["matched"]),
            "per_scenario": det_rows,
        },
        "validation_logic_tests": validation_tests,
        "live_llm": live_summary,
    }


def _summarize_live_cache(cache_payload: dict[str, Any]) -> dict[str, Any]:
    rows = cache_payload.get("scenarios", [])
    n = len(rows) or 1
    llm_only = [r for r in rows if not r.get("fallback_triggered")]
    # If every scenario fell back (e.g. API errors / rate limits), the "match rate" below is the
    # deterministic fallback's score, not the LLM's. Say so instead of reporting it as LLM accuracy.
    if rows and not llm_only:
        status = "llm_unavailable_all_fallback"
    elif len(llm_only) < len(rows):
        status = "evaluated_from_live_cache_partial"
    else:
        status = "evaluated_from_live_cache"
    errors = sorted({str(r.get("analysis_error")).split(":")[0] for r in rows if r.get("analysis_error")})
    return {
        "status": status,
        "llm_answered_scenarios": len(llm_only),
        "analysis_errors": errors,
        "provider": cache_payload.get("provider"),
        "model": cache_payload.get("model"),
        "temperature": cache_payload.get("temperature"),
        "recorded_at": cache_payload.get("recorded_at"),
        "total_scenarios": len(rows),
        "root_cause_match_rate": round(sum(1 for r in rows if r.get("matched")) / n, 4),
        "llm_only_match_rate": round(
            sum(1 for r in llm_only if r.get("matched")) / len(llm_only), 4
        )
        if llm_only
        else None,
        "fallback_trigger_rate": round(sum(1 for r in rows if r.get("fallback_triggered")) / n, 4),
        "evidence_validation_failure_rate": round(
            sum(1 for r in rows if r.get("evidence_validation_failed")) / n, 4
        ),
        "per_scenario": rows,
    }
