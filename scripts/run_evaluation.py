"""Run honest chronological evaluation across detectors, datasets, retrieval, LLM, and forecasting.

Usage (from OpsGenie-Lite root):
    python -m scripts.run_evaluation
    python -m scripts.run_evaluation --include-external
    python -m scripts.run_evaluation --include-external --live-llm
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.ml.eval_components import (  # noqa: E402
    evaluate_incident_retrieval,
    evaluate_investigation_layer,
)
from backend.ml.evaluation import run_honest_evaluation  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run OpsGenie-Lite evaluation suite")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--include-external",
        action="store_true",
        help="Include SMD, NAB, and recorded Windows telemetry if present on disk",
    )
    parser.add_argument(
        "--live-llm",
        action="store_true",
        help="Run live Groq investigation benchmark once and cache raw responses",
    )
    args = parser.parse_args(argv)

    out = ROOT / "datasets" / "evaluation_report.json"
    legacy = ROOT / "datasets" / "evaluation_report_v1_legacy.json"
    if out.exists() and not legacy.exists():
        shutil.copy2(out, legacy)

    report = run_honest_evaluation(seed=args.seed, include_external=args.include_external)
    report["incident_retrieval"] = evaluate_incident_retrieval()
    report["investigation_layer"] = evaluate_investigation_layer(run_live_llm=args.live_llm)

    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Saved report to {out}")
    print(
        json.dumps(
            {
                "live_detector": report["live_detector"],
                "synthetic_comparison": {
                    k: {
                        mk: mv
                        for mk, mv in v.items()
                        if mk in ("applicable", "precision", "recall", "f1", "roc_auc", "inference_latency_ms")
                    }
                    for k, v in report["detector_comparison"].items()
                },
                "incident_retrieval_65_35": report["incident_retrieval"]["current_65_35"],
                "investigation_fallback_match": report["investigation_layer"]["deterministic_fallback"]["root_cause_match_rate"],
                "investigation_live_llm_status": report["investigation_layer"]["live_llm"].get("status"),
                "forecasting_brier": report["forecasting"].get("brier_score"),
                "forecasting_breach_events": report["forecasting"].get("breach_events"),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
