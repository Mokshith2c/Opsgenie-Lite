"""Controlled Windows agent telemetry collection with bounded CPU/memory stress.

Safety guards:
- Requires explicit `--confirm-stress` flag to execute stress workload.
- Hard caps on phase durations, CPU worker count, and memory allocation.
- Always terminates worker processes and releases memory on exit or interrupt.
- Records explicit fault start/end timestamps and per-sample ground-truth labels
  into a JSONL fixture for offline replay in evaluation.

Usage:
    python -m scripts.collect_windows_telemetry --confirm-stress
"""
from __future__ import annotations

import argparse
import json
import multiprocessing
import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psutil

ROOT = Path(__file__).resolve().parents[1]
WIN_AGENT_DIR = ROOT / "monitoring-agents" / "windows-agent"
if str(WIN_AGENT_DIR) not in sys.path:
    sys.path.insert(0, str(WIN_AGENT_DIR))

from agent import MetricCollector  # type: ignore  # noqa: E402

DEFAULT_OUT = ROOT / "datasets" / "windows_stress_fixture.jsonl"

MAX_BASELINE_SEC = 120.0
MAX_STRESS_SEC = 90.0
MAX_RECOVERY_SEC = 60.0
MAX_TOTAL_SEC = 240.0
MAX_MEMORY_MB = 1024


def _cpu_spin_worker(stop_event: Any) -> None:
    """Bounded CPU worker loop that checks stop_event frequently for clean shutdown."""
    x = 1.0001
    while not stop_event.is_set():
        for _ in range(250_000):
            x = (x * 1.000001) % 1000.0


def _bounded_memory_alloc_mb(requested_mb: int) -> int:
    avail_mb = int(psutil.virtual_memory().available / (1024 * 1024))
    safe_cap = max(0, min(MAX_MEMORY_MB, int(avail_mb * 0.25)))
    return max(0, min(int(requested_mb), safe_cap))


def collect_telemetry(args: argparse.Namespace) -> int:
    if not args.confirm_stress:
        print(
            "Refusing to run controlled stress without --confirm-stress.\n"
            "Re-run with: python -m scripts.collect_windows_telemetry --confirm-stress",
            file=sys.stderr,
        )
        return 2

    baseline_sec = min(MAX_BASELINE_SEC, max(10.0, float(args.baseline_seconds)))
    stress_sec = min(MAX_STRESS_SEC, max(5.0, float(args.stress_seconds)))
    recovery_sec = min(MAX_RECOVERY_SEC, max(5.0, float(args.recovery_seconds)))
    if baseline_sec + stress_sec + recovery_sec > MAX_TOTAL_SEC:
        print(f"Total duration exceeds hard limit ({MAX_TOTAL_SEC}s).", file=sys.stderr)
        return 2

    interval = max(0.5, min(10.0, float(args.interval)))
    max_workers = max(1, (os.cpu_count() or 2) // 2)
    cpu_workers = max(1, min(int(args.cpu_workers), max_workers))
    mem_mb = _bounded_memory_alloc_mb(args.memory_mb)

    collector = MetricCollector(disk_path=args.disk_path)
    time.sleep(0.5)

    stop_event = multiprocessing.Event()
    workers: list[multiprocessing.Process] = []
    mem_buf: bytearray | None = None
    interrupted = False

    def _cleanup() -> None:
        nonlocal mem_buf
        stop_event.set()
        for p in workers:
            if p.is_alive():
                p.terminate()
        for p in workers:
            p.join(timeout=2.0)
            if p.is_alive():
                p.kill()
        workers.clear()
        mem_buf = None

    def _on_signal(_sig: int, _frame: Any) -> None:
        nonlocal interrupted
        interrupted = True
        _cleanup()

    signal.signal(signal.SIGINT, _on_signal)
    signal.signal(signal.SIGTERM, _on_signal)

    rows: list[dict[str, Any]] = []
    stress_start_iso: str | None = None
    stress_end_iso: str | None = None

    def _record_phase(phase: str, is_anom: bool, duration: float, min_samples: int = 0) -> None:
        deadline = time.monotonic() + duration
        count = 0
        hard_cap_deadline = time.monotonic() + max(duration * 2.0, duration + 35.0)
        while not interrupted and ((time.monotonic() < deadline) or (count < min_samples and time.monotonic() < hard_cap_deadline)):
            sample = collector.collect()
            sample["data_source"] = "REAL"
            sample["label_phase"] = phase
            sample["label_is_anomaly"] = is_anom
            rows.append(sample)
            count += 1
            print(
                f"[{phase}] n={len(rows)} cpu={sample['cpu_percent']}% "
                f"ram={sample['ram_percent']}% temp={sample['temperature_c']}"
            )
            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(interval, remaining))

    try:
        print(f"Starting baseline ({baseline_sec:.0f}s, min {args.min_baseline_samples} samples)...")
        _record_phase("baseline", False, baseline_sec, min_samples=max(0, int(args.min_baseline_samples)))

        if not interrupted:
            stress_start_iso = datetime.now(timezone.utc).isoformat()
            print(f"Starting bounded stress ({stress_sec:.0f}s, {cpu_workers} CPU workers, {mem_mb} MB RAM)...")
            if mem_mb > 0:
                mem_buf = bytearray(mem_mb * 1024 * 1024)
                # Touch pages sparsely so RSS actually reflects allocation
                for off in range(0, len(mem_buf), 4096):
                    mem_buf[off] = 1
            for _ in range(cpu_workers):
                proc = multiprocessing.Process(target=_cpu_spin_worker, args=(stop_event,), daemon=True)
                proc.start()
                workers.append(proc)
            _record_phase("cpu_memory_stress", True, stress_sec)
            stress_end_iso = datetime.now(timezone.utc).isoformat()
            _cleanup()

        if not interrupted:
            print(f"Starting recovery ({recovery_sec:.0f}s)...")
            _record_phase("recovery", False, recovery_sec)
    finally:
        _cleanup()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        "\n".join(json.dumps(r) for r in rows) + ("\n" if rows else ""),
        encoding="utf-8",
    )
    meta_path = out_path.with_suffix(".meta.json")
    meta_path.write_text(
        json.dumps(
            {
                "collected_at": datetime.now(timezone.utc).isoformat(),
                "interrupted": interrupted,
                "sample_count": len(rows),
                "baseline_samples": sum(1 for r in rows if r["label_phase"] == "baseline"),
                "stress_samples": sum(1 for r in rows if r["label_phase"] == "cpu_memory_stress"),
                "recovery_samples": sum(1 for r in rows if r["label_phase"] == "recovery"),
                "stress_start": stress_start_iso,
                "stress_end": stress_end_iso,
                "cpu_workers": cpu_workers,
                "memory_mb_allocated": mem_mb,
                "interval_seconds": interval,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"Saved {len(rows)} real Windows telemetry samples to {out_path}")
    return 1 if interrupted else 0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Controlled Windows agent telemetry collector")
    p.add_argument("--confirm-stress", action="store_true", help="Explicit confirmation to run bounded local stress")
    p.add_argument("--baseline-seconds", type=float, default=50.0)
    p.add_argument("--min-baseline-samples", type=int, default=22)
    p.add_argument("--stress-seconds", type=float, default=22.0)
    p.add_argument("--recovery-seconds", type=float, default=12.0)
    p.add_argument("--interval", type=float, default=0.5)
    p.add_argument("--cpu-workers", type=int, default=4)
    p.add_argument("--memory-mb", type=int, default=256)
    p.add_argument("--disk-path", default="C:\\")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    return p.parse_args()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(collect_telemetry(parse_args()))
