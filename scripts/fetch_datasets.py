"""Opt-in downloader for pinned public SMD and NAB benchmark subsets.

Downloads a small, pinned subset into gitignored `data/external/`:
- Server Machine Dataset (SMD) from NetManAIOps/OmniAnomaly (MIT License)
- Numenta Anomaly Benchmark (NAB) CPU utilization series from numenta/NAB (MIT License)

Usage (from project root):
    python -m scripts.fetch_datasets
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_DIR = ROOT / "data" / "external"

SMD_REPO = "NetManAIOps/OmniAnomaly"
SMD_COMMIT = "7fb0e0acf89ea49908896bcc9f9e80fcfff6baf4"
SMD_LICENSE = "MIT"
SMD_MACHINES = ("machine-1-1.txt", "machine-2-1.txt")

NAB_REPO = "numenta/NAB"
NAB_COMMIT = "ea702d75cc2258d9d7dd35ca8e5e2539d71f3140"
NAB_LICENSE = "MIT"
NAB_CPU_FILES = (
    "data/realAWSCloudwatch/ec2_cpu_utilization_24ae8d.csv",
    "data/realAWSCloudwatch/ec2_cpu_utilization_fe7f93.csv",
    "data/realAWSCloudwatch/rds_cpu_utilization_cc0c53.csv",
)


def _download_file(client: httpx.Client, url: str, dest: Path) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    resp = client.get(url, follow_redirects=True)
    resp.raise_for_status()
    data = resp.content
    dest.write_bytes(data)
    return {
        "url": url,
        "path": str(dest.relative_to(ROOT)),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def fetch_all(smd: bool = True, nab: bool = True, dry_run: bool = False) -> dict[str, Any]:
    targets: list[tuple[str, Path, str]] = []
    if smd:
        base = f"https://raw.githubusercontent.com/{SMD_REPO}/{SMD_COMMIT}"
        targets.append((f"{base}/LICENSE", EXTERNAL_DIR / "smd" / "LICENSE", SMD_LICENSE))
        for m in SMD_MACHINES:
            for sub in ("train", "test", "test_label"):
                targets.append(
                    (
                        f"{base}/ServerMachineDataset/{sub}/{m}",
                        EXTERNAL_DIR / "smd" / sub / m,
                        SMD_LICENSE,
                    )
                )

    if nab:
        base = f"https://raw.githubusercontent.com/{NAB_REPO}/{NAB_COMMIT}"
        targets.append((f"{base}/LICENSE.txt", EXTERNAL_DIR / "nab" / "LICENSE.txt", NAB_LICENSE))
        targets.append(
            (
                f"{base}/labels/combined_windows.json",
                EXTERNAL_DIR / "nab" / "labels" / "combined_windows.json",
                NAB_LICENSE,
            )
        )
        for rel in NAB_CPU_FILES:
            targets.append((f"{base}/{rel}", EXTERNAL_DIR / "nab" / rel, NAB_LICENSE))

    if dry_run:
        return {"dry_run": True, "targets": [{"url": u, "dest": str(p), "license": lic} for u, p, lic in targets]}

    downloaded: list[dict[str, Any]] = []
    with httpx.Client(timeout=30.0) as client:
        for url, dest, lic in targets:
            info = _download_file(client, url, dest)
            info["license"] = lic
            downloaded.append(info)
            print(f"Downloaded {info['path']} ({info['bytes']} bytes)")

    manifest = {
        "fetched_at": datetime.now(timezone.utc).isoformat(),
        "sources": {
            "smd": {"repo": SMD_REPO, "commit": SMD_COMMIT, "license": SMD_LICENSE, "machines": list(SMD_MACHINES)},
            "nab": {"repo": NAB_REPO, "commit": NAB_COMMIT, "license": NAB_LICENSE, "files": list(NAB_CPU_FILES)},
        },
        "files": downloaded,
    }
    manifest_path = EXTERNAL_DIR / "MANIFEST.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote manifest to {manifest_path}")
    return manifest


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Download pinned SMD and NAB dataset subsets into data/external/")
    p.add_argument("--smd-only", action="store_true", help="Download only SMD files")
    p.add_argument("--nab-only", action="store_true", help="Download only NAB files")
    p.add_argument("--dry-run", action="store_true", help="Print pinned URLs without downloading")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    do_smd = not args.nab_only
    do_nab = not args.smd_only
    res = fetch_all(smd=do_smd, nab=do_nab, dry_run=args.dry_run)
    if args.dry_run:
        print(json.dumps(res, indent=2))
