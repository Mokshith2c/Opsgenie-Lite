from datetime import timedelta
from backend.database.store import utcnow
from backend.ml.evaluation import run_honest_evaluation
from backend.ml.predictor import forecast_metrics
from backend.services.research import analyze_research_insights, detect_change_points, detect_concept_drift


def test_forecast_refuses_insufficient_history_and_forecasts_trend():
    t0 = utcnow()
    short = [{"timestamp": t0, "cpu_percent": 20.0, "ram_percent": 40.0, "disk_percent": 50.0}]
    assert forecast_metrics(short)["ready"] is False

    # Rising RAM series (memory leak pattern)
    hist = [
        {
            "timestamp": t0 + timedelta(seconds=5 * i),
            "cpu_percent": 25.0,
            "ram_percent": 40.0 + i * 1.5,
            "disk_percent": 50.0,
        }
        for i in range(25)
    ]
    fc = forecast_metrics(hist, horizons_minutes=(5, 15))
    assert fc["ready"] is True
    ram_fc = fc["forecasts"]["ram_percent"]
    assert ram_fc["horizons"][1]["predicted"] > ram_fc["current"]
    assert 0.0 <= fc["highest_breach_risk"] <= 1.0


def test_honest_synthetic_evaluation_metrics_reasonable():
    report = run_honest_evaluation(seed=42)
    ad = report["anomaly_detection"]
    assert report["data_source"] == "SIMULATED"
    assert report["live_detector"] == "thresholds+rolling_baseline"
    assert ad["is_live_detector"] is True
    assert ad["precision"] >= 0.70
    assert ad["recall"] >= 0.65
    assert ad["false_positive_rate"] <= 0.15
    assert set(report["detector_comparison"]) == {
        "static_thresholds",
        "thresholds_and_rolling_baseline",
        "isolation_forest",
    }
    for det_res in report["detector_comparison"].values():
        assert det_res["applicable"] is True
        assert "inference_latency_ms" in det_res
        assert "roc_auc" in det_res
    assert len(report["per_scenario"]) == 9
    assert len(report["limitations"]) >= 2


def test_research_drift_and_change_point_detection():
    t0 = utcnow()
    # Regime shift at index 20: CPU jumps from ~20% to ~68%
    hist = []
    for i in range(40):
        cpu = 20.0 + (i % 3) if i < 20 else 68.0 + (i % 3)
        hist.append({"timestamp": t0 + timedelta(seconds=5 * i), "cpu_percent": cpu, "ram_percent": 45.0, "disk_percent": 50.0})

    drift = detect_concept_drift(hist, min_total=30)
    assert drift["ready"] is True
    assert drift["drift_detected"] is True
    assert drift["metrics"]["cpu_percent"]["drift_detected"] is True

    cps = detect_change_points(hist, window=8)
    assert len(cps) >= 1
    assert cps[0]["metric"] == "cpu_percent"
    assert 16 <= cps[0]["index"] <= 24

    insights = analyze_research_insights("m1", hist, min_baseline_samples=20)
    assert insights["abstention"] is False
    assert "cpu_percent" in insights["latest_attribution"]
