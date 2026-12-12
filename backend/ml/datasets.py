"""Reusable dataset loaders and schema adapters for anomaly detection evaluation.

Supports:
1. Synthetic benchmark (datasets/synthetic_benchmark.py)
2. Server Machine Dataset (SMD: NetManAIOps/OmniAnomaly)
3. Numenta Anomaly Benchmark (NAB: CPU-utilization series only)
4. Recorded real Windows agent telemetry (controlled stress test JSONL/JSON)

Unavailable metrics are preserved as None (never fabricated). Incompatible
external series (e.g. non-CPU NAB streams) are rejected explicitly rather than
forced into the server telemetry schema.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from datasets.synthetic_benchmark import generate_labelled_benchmark

ROOT_DIR = Path(__file__).resolve().parents[2]
DEFAULT_EXTERNAL_DIR = ROOT_DIR / "data" / "external"
DEFAULT_WINDOWS_FIXTURE = ROOT_DIR / "datasets" / "windows_stress_fixture.jsonl"

COMPATIBLE_NAB_PATTERNS = ("ec2_cpu_utilization_", "rds_cpu_utilization_")


def sha256_file(path: Path) -> Optional[str]:
    if not path.exists() or not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_optional_float(token: str) -> Optional[float]:
    cleaned = token.strip()
    if not cleaned or cleaned.lower() in {"nan", "null", "none", "na", "n/a"}:
        return None
    val = float(cleaned)
    return val if math.isfinite(val) else None


def _parse_utc_timestamp(raw: str) -> datetime:
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load_synthetic_episodes(seed: int = 42) -> list[dict[str, Any]]:
    """Load the 9 labelled synthetic episodes in unified evaluation format."""
    raw_episodes = generate_labelled_benchmark(seed=seed)
    episodes: list[dict[str, Any]] = []
    for ep in raw_episodes:
        samples = ep["samples"]
        first_row = samples[0] if samples else {}
        feature_keys = [
            k
            for k in (
                "cpu_percent",
                "ram_percent",
                "disk_percent",
                "net_sent_per_sec",
                "net_recv_per_sec",
                "load_avg_1m",
                "temperature_c",
                "disk_io_errors",
            )
            if any(r.get(k) is not None for r in samples)
        ]
        episodes.append(
            {
                "episode_id": ep["episode_id"],
                "dataset": "synthetic",
                "data_source": "SIMULATED",
                "train_split": int(ep["train_split"]),
                "feature_keys": feature_keys,
                "has_physical_units": True,
                "std_floor": 1.0,
                "samples": samples,
                "metadata": {
                    "seed": seed,
                    "has_temperature": first_row.get("temperature_c") is not None,
                },
            }
        )
    return episodes


def load_smd_episodes(
    smd_dir: Path,
    machines: Optional[Sequence[str]] = None,
    max_test_samples: Optional[int] = None,
) -> list[dict[str, Any]]:
    """Load Server Machine Dataset (SMD) machine files into unified evaluation episodes.

    SMD files are comma-separated [0, 1]-normalized anonymized server metrics across
    38 dimensions with explicit `train/`, `test/`, and `test_label/` files.
    """
    train_dir = smd_dir / "train"
    test_dir = smd_dir / "test"
    label_dir = smd_dir / "test_label"
    if not (train_dir.exists() and test_dir.exists() and label_dir.exists()):
        raise FileNotFoundError(
            f"SMD directory '{smd_dir}' must contain train/, test/, and test_label/ subdirectories."
        )

    files = sorted(train_dir.glob("*.txt"))
    if machines is not None:
        wanted = {m if m.endswith(".txt") else f"{m}.txt" for m in machines}
        files = [f for f in files if f.name in wanted]

    episodes: list[dict[str, Any]] = []
    for train_file in files:
        name = train_file.name
        test_file = test_dir / name
        label_file = label_dir / name
        if not test_file.exists() or not label_file.exists():
            continue

        train_rows_raw = [
            [_parse_optional_float(tok) for tok in line.split(",")]
            for line in train_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        test_rows_raw = [
            [_parse_optional_float(tok) for tok in line.split(",")]
            for line in test_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        labels_raw = [
            int(line.strip())
            for line in label_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if len(test_rows_raw) != len(labels_raw):
            raise ValueError(
                f"SMD length mismatch for {name}: {len(test_rows_raw)} test rows vs {len(labels_raw)} labels."
            )
        if not train_rows_raw or not test_rows_raw:
            continue

        if max_test_samples is not None and max_test_samples > 0:
            test_rows_raw = test_rows_raw[:max_test_samples]
            labels_raw = labels_raw[:max_test_samples]

        n_dims = len(train_rows_raw[0])
        feature_keys = [f"smd_{i}" for i in range(n_dims)]
        samples: list[dict[str, Any]] = []

        for row in train_rows_raw:
            if len(row) != n_dims:
                raise ValueError(f"SMD dimension mismatch in {train_file}: expected {n_dims}, got {len(row)}")
            rec = {f"smd_{i}": row[i] for i in range(n_dims)}
            rec["label_is_anomaly"] = False
            rec["data_source"] = "EXTERNAL_BENCHMARK"
            samples.append(rec)

        for row, lbl in zip(test_rows_raw, labels_raw):
            if len(row) != n_dims:
                raise ValueError(f"SMD dimension mismatch in {test_file}: expected {n_dims}, got {len(row)}")
            rec = {f"smd_{i}": row[i] for i in range(n_dims)}
            rec["label_is_anomaly"] = bool(lbl == 1)
            rec["data_source"] = "EXTERNAL_BENCHMARK"
            samples.append(rec)

        episodes.append(
            {
                "episode_id": f"smd_{train_file.stem}",
                "dataset": "smd",
                "data_source": "EXTERNAL_BENCHMARK",
                "train_split": len(train_rows_raw),
                "feature_keys": feature_keys,
                "has_physical_units": False,
                "std_floor": 0.05,
                "samples": samples,
                "metadata": {
                    "machine": train_file.stem,
                    "dimensions": n_dims,
                    "train_samples": len(train_rows_raw),
                    "test_samples": len(test_rows_raw),
                    "positives": sum(1 for lbl in labels_raw if lbl == 1),
                    "hashes": {
                        "train": sha256_file(train_file),
                        "test": sha256_file(test_file),
                        "test_label": sha256_file(label_file),
                    },
                },
            }
        )
    return episodes


def is_compatible_nab_series(filename: str) -> bool:
    """Only NAB CPU percentage utilization series match OpsGenie-Lite's CPU metric semantics."""
    base = Path(filename).name
    return any(base.startswith(prefix) for prefix in COMPATIBLE_NAB_PATTERNS)


def _load_nab_windows(nab_dir: Path) -> tuple[dict[str, list[tuple[datetime, datetime]]], Optional[str]]:
    win_path = nab_dir / "labels" / "combined_windows.json"
    if win_path.exists():
        raw = json.loads(win_path.read_text(encoding="utf-8"))
        out: dict[str, list[tuple[datetime, datetime]]] = {}
        for rel_key, spans in raw.items():
            parsed_spans = []
            for span in spans:
                if len(span) == 2:
                    parsed_spans.append((_parse_utc_timestamp(span[0]), _parse_utc_timestamp(span[1])))
            out[rel_key] = parsed_spans
        return out, sha256_file(win_path)

    lbl_path = nab_dir / "labels" / "combined_labels.json"
    if lbl_path.exists():
        raw = json.loads(lbl_path.read_text(encoding="utf-8"))
        out = {}
        for rel_key, stamps in raw.items():
            out[rel_key] = [(_parse_utc_timestamp(ts), _parse_utc_timestamp(ts)) for ts in stamps]
        return out, sha256_file(lbl_path)

    raise FileNotFoundError(
        f"NAB labels not found under '{nab_dir / 'labels'}' (expected combined_windows.json or combined_labels.json)."
    )


def load_nab_episodes(
    nab_dir: Path,
    relative_files: Optional[Sequence[str]] = None,
    strict: bool = True,
    max_samples: Optional[int] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Load compatible NAB CPU utilization CSV files with ground-truth anomaly windows.

    Returns (episodes, skipped_incompatible). When `strict=True` and an explicit
    incompatible file is requested, raises ValueError.
    """
    windows_by_key, labels_hash = _load_nab_windows(nab_dir)
    data_root = nab_dir / "data"
    if not data_root.exists():
        raise FileNotFoundError(f"NAB data directory not found at '{data_root}'.")

    if relative_files is not None:
        rel_list = [Path(p).as_posix() for p in relative_files]
    else:
        rel_list = sorted(
            p.relative_to(data_root).as_posix()
            for p in data_root.rglob("*.csv")
        )

    episodes: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []

    for rel in rel_list:
        if not is_compatible_nab_series(rel):
            msg = "Incompatible NAB metric stream (only CPU percentage utilization series map cleanly to cpu_percent)."
            if strict and relative_files is not None:
                raise ValueError(f"{rel}: {msg}")
            skipped.append({"file": rel, "reason": msg})
            continue

        csv_path = data_root / rel
        if not csv_path.exists():
            continue

        spans = windows_by_key.get(rel, [])
        samples: list[dict[str, Any]] = []
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames or "timestamp" not in reader.fieldnames or "value" not in reader.fieldnames:
                raise ValueError(f"NAB CSV '{csv_path}' must have 'timestamp' and 'value' columns.")
            for row in reader:
                ts = _parse_utc_timestamp(row["timestamp"])
                val = _parse_optional_float(row["value"])
                if val is not None and not (0.0 <= val <= 100.0):
                    raise ValueError(
                        f"NAB file '{rel}' contains out-of-range CPU value {val}; incompatible with percent [0, 100]."
                    )
                in_window = any(start <= ts <= end for start, end in spans)
                samples.append(
                    {
                        "timestamp": ts,
                        "data_source": "EXTERNAL_BENCHMARK",
                        "cpu_percent": None if val is None else round(val, 4),
                        "ram_percent": None,
                        "disk_percent": None,
                        "net_sent_per_sec": None,
                        "net_recv_per_sec": None,
                        "load_avg_1m": None,
                        "temperature_c": None,
                        "disk_io_errors": None,
                        "label_is_anomaly": bool(in_window),
                    }
                )
                if max_samples is not None and len(samples) >= max_samples:
                    break

        if len(samples) < 30:
            skipped.append({"file": rel, "reason": f"Too few samples ({len(samples)} < 30)."})
            continue

        # Standard NAB probation period (first 15%, minimum 20 samples), avoiding cutting mid-anomaly if possible
        probation = max(20, int(round(len(samples) * 0.15)))
        first_anom = next((i for i, s in enumerate(samples) if s["label_is_anomaly"]), None)
        if first_anom is not None and first_anom >= 20:
            train_split = min(probation, first_anom)
        else:
            train_split = min(probation, len(samples) - 10)

        episodes.append(
            {
                "episode_id": f"nab_{Path(rel).stem}",
                "dataset": "nab",
                "data_source": "EXTERNAL_BENCHMARK",
                "train_split": train_split,
                "feature_keys": ["cpu_percent"],
                "has_physical_units": True,
                "std_floor": 1.0,
                "samples": samples,
                "metadata": {
                    "file": rel,
                    "total_samples": len(samples),
                    "evaluated_samples": len(samples) - train_split,
                    "positives_in_eval": sum(1 for s in samples[train_split:] if s["label_is_anomaly"]),
                    "hashes": {"csv": sha256_file(csv_path), "labels": labels_hash},
                },
            }
        )

    return episodes, skipped


def load_windows_telemetry_episodes(path: Path) -> list[dict[str, Any]]:
    """Load recorded real Windows agent telemetry fixture (JSONL or JSON) with fault labels."""
    if not path.exists():
        raise FileNotFoundError(f"Windows telemetry file not found: '{path}'.")

    raw_text = path.read_text(encoding="utf-8").strip()
    if not raw_text:
        return []
    if raw_text.startswith("["):
        rows = json.loads(raw_text)
    else:
        rows = [json.loads(line) for line in raw_text.splitlines() if line.strip()]

    samples: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if isinstance(item.get("timestamp"), str):
            item["timestamp"] = _parse_utc_timestamp(item["timestamp"])
        item.setdefault("data_source", "REAL")
        item["label_is_anomaly"] = bool(item.get("label_is_anomaly", False))
        samples.append(item)

    if len(samples) < 25:
        raise ValueError(f"Windows telemetry fixture '{path}' needs >= 25 samples (got {len(samples)}).")

    first_anom = next((i for i, s in enumerate(samples) if s["label_is_anomaly"]), None)
    train_split = first_anom if (first_anom is not None and first_anom >= 20) else min(20, len(samples) // 2)
    if train_split < 20:
        raise ValueError("Windows telemetry fixture needs at least 20 clean baseline samples before stress starts.")

    candidate_keys = (
        "cpu_percent",
        "ram_percent",
        "disk_percent",
        "net_sent_per_sec",
        "net_recv_per_sec",
        "load_avg_1m",
        "temperature_c",
        "disk_io_errors",
    )
    feature_keys = [k for k in candidate_keys if any(s.get(k) is not None for s in samples[:train_split])]

    return [
        {
            "episode_id": f"win_{path.stem}",
            "dataset": "windows_telemetry",
            "data_source": "REAL",
            "train_split": train_split,
            "feature_keys": feature_keys,
            "has_physical_units": True,
            "std_floor": 1.0,
            "samples": samples,
            "metadata": {
                "file": path.name,
                "hash": sha256_file(path),
                "total_samples": len(samples),
                "evaluated_samples": len(samples) - train_split,
                "positives_in_eval": sum(1 for s in samples[train_split:] if s["label_is_anomaly"]),
                "available_features": feature_keys,
                "unavailable_features": [k for k in candidate_keys if k not in feature_keys],
            },
        }
    ]
