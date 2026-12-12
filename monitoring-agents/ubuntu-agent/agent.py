"""OpsGenie-Lite Ubuntu / Linux Monitoring Agent (psutil).

Registers once with X-Enrollment-Key, saves bearer token with 0600 permissions,
collects aggregate system metrics + load_avg_1m + locally redacted top processes,
and posts them every few seconds to the OpsGenie-Lite FastAPI backend.

Supports --host-machine-id so VirtualBox Ubuntu guests explicitly report that
they share physical resources with the Windows host.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import signal
import socket
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import httpx
import psutil

from redactor import redact_payload, redact_text

DEFAULT_TOKEN_FILE = Path.home() / ".opsgenie_ubuntu_agent.json"


def _detect_os_name() -> str:
    os_release = Path("/etc/os-release")
    if os_release.exists():
        for line in os_release.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')[:128]
    return f"Linux {platform.release()}"[:128]


def _read_temperature_c() -> Optional[float]:
    """Read Linux thermal sensors if available; return None in VMs without sensors."""
    fn = getattr(psutil, "sensors_temperatures", None)
    if fn is None:
        return None
    try:
        sensors = fn() or {}
        readings = [
            entry.current
            for entries in sensors.values()
            for entry in entries
            if entry.current is not None and -40.0 < entry.current < 150.0
        ]
        return round(sum(readings) / len(readings), 2) if readings else None
    except Exception:
        return None


def _read_load_avg_1m() -> Optional[float]:
    try:
        return round(float(os.getloadavg()[0]), 3)
    except (AttributeError, OSError):
        return None


def _collect_top_processes(limit: int = 5) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collect minimal process metadata (never cmdline, username, or environ)."""
    procs: list[dict[str, Any]] = []
    for p in psutil.process_iter(attrs=["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            info = p.info
            if info.get("pid") == 0:
                continue
            procs.append(
                {
                    "pid": info["pid"],
                    "name": info.get("name") or "unknown",
                    "cpu_percent": info.get("cpu_percent") or 0.0,
                    "memory_percent": info.get("memory_percent") or 0.0,
                }
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    top_cpu = sorted(procs, key=lambda x: x["cpu_percent"], reverse=True)[:limit]
    top_mem = sorted(procs, key=lambda x: x["memory_percent"], reverse=True)[:limit]
    return top_cpu, top_mem


class MetricCollector:
    """Stateful psutil collector that computes accurate network byte/sec rates."""

    def __init__(self, disk_path: str = "/") -> None:
        self.disk_path = disk_path
        self._prev_net = psutil.net_io_counters()
        self._prev_ts = time.monotonic()
        for p in psutil.process_iter(attrs=["pid"]):
            try:
                p.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        psutil.cpu_percent(interval=None)

    def collect(self) -> dict[str, Any]:
        now_mono = time.monotonic()
        dt = max(now_mono - self._prev_ts, 0.1)
        net = psutil.net_io_counters()
        sent_rate = max(0.0, (net.bytes_sent - self._prev_net.bytes_sent) / dt)
        recv_rate = max(0.0, (net.bytes_recv - self._prev_net.bytes_recv) / dt)
        self._prev_net = net
        self._prev_ts = now_mono

        cpu = float(psutil.cpu_percent(interval=0.2))
        ram = float(psutil.virtual_memory().percent)
        disk = float(psutil.disk_usage(self.disk_path).percent)
        uptime = int(max(0, time.time() - psutil.boot_time()))
        top_cpu, top_mem = _collect_top_processes()

        raw_payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cpu_percent": round(min(100.0, max(0.0, cpu)), 2),
            "ram_percent": round(min(100.0, max(0.0, ram)), 2),
            "disk_percent": round(min(100.0, max(0.0, disk)), 2),
            "net_bytes_sent": int(net.bytes_sent),
            "net_bytes_recv": int(net.bytes_recv),
            "net_sent_per_sec": round(sent_rate, 2),
            "net_recv_per_sec": round(recv_rate, 2),
            "uptime_seconds": uptime,
            "load_avg_1m": _read_load_avg_1m(),
            "temperature_c": _read_temperature_c(),
            "top_cpu_processes": top_cpu,
            "top_mem_processes": top_mem,
        }
        return redact_payload(raw_payload)


def load_credentials(token_file: Path) -> Optional[dict[str, str]]:
    if not token_file.exists():
        return None
    try:
        data = json.loads(token_file.read_text(encoding="utf-8"))
        if data.get("machine_id") and data.get("agent_token"):
            return data
    except Exception:
        return None
    return None


def save_credentials(token_file: Path, machine_id: str, agent_token: str) -> None:
    token_file.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"machine_id": machine_id, "agent_token": agent_token}, indent=2)
    # Create the file with owner-only permissions from the start (no window where the token is world-readable).
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    try:
        os.chmod(token_file, 0o600)  # tighten an already-existing file
    except OSError:
        pass


def register_machine(
    client: httpx.Client,
    base_url: str,
    enrollment_key: str,
    host_machine_id: Optional[str],
    previous_machine_id: Optional[str] = None,
) -> tuple[str, str]:
    hostname = redact_text(socket.gethostname(), max_len=128)
    body: dict[str, Any] = {
        "hostname": hostname,
        "os_name": _detect_os_name(),
        "platform": "linux",
        "data_source": "REAL",
    }
    if host_machine_id:
        body["host_machine_id"] = host_machine_id
    if previous_machine_id:
        # Ask the backend to keep our identity (and history) instead of creating a duplicate
        body["machine_id"] = previous_machine_id
    resp = client.post(
        f"{base_url}/api/v1/machines/register",
        json=body,
        headers={"X-Enrollment-Key": enrollment_key},
    )
    resp.raise_for_status()
    data = resp.json()
    return data["machine_id"], data["agent_token"]


def run_agent(args: argparse.Namespace) -> int:
    base_url = args.url.rstrip("/")
    token_file = Path(args.token_file)
    running = True

    def _stop(_signum: int, _frame: Any) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    collector = MetricCollector(disk_path=args.disk_path)
    backoff = 1.0

    with httpx.Client(timeout=10.0) as client:
        creds = load_credentials(token_file)
        if creds is None:
            if not args.enrollment_key:
                print("ERROR: --enrollment-key or ENROLLMENT_KEY is required for initial registration.", file=sys.stderr)
                return 2
            reg_backoff = 1.0
            while True:  # retry until the backend is reachable instead of crashing on startup
                try:
                    machine_id, agent_token = register_machine(
                        client, base_url, args.enrollment_key, args.host_machine_id
                    )
                    break
                except httpx.HTTPStatusError as exc:
                    print(f"[ubuntu-agent] Registration rejected ({exc.response.status_code}); check the enrollment key.", file=sys.stderr)
                    return 2
                except httpx.HTTPError as exc:
                    if args.once or not running:
                        print(f"[ubuntu-agent] Registration failed ({exc})", file=sys.stderr)
                        return 1
                    print(f"[ubuntu-agent] Backend unreachable ({exc}); retrying in {reg_backoff:.0f}s", file=sys.stderr)
                    time.sleep(reg_backoff)
                    reg_backoff = min(reg_backoff * 2.0, 30.0)
            save_credentials(token_file, machine_id, agent_token)
            print(f"[ubuntu-agent] Registered as {machine_id} (credentials saved to {token_file})")
        else:
            machine_id = creds["machine_id"]
            agent_token = creds["agent_token"]
            print(f"[ubuntu-agent] Using existing registration {machine_id}")

        time.sleep(0.5)

        while running:
            payload = collector.collect()
            try:
                resp = client.post(
                    f"{base_url}/api/v1/metrics",
                    json=payload,
                    headers={"Authorization": f"Bearer {agent_token}"},
                )
                if resp.status_code == 401 and args.enrollment_key:
                    print("[ubuntu-agent] Token rejected (401); re-registering...")
                    machine_id, agent_token = register_machine(
                        client, base_url, args.enrollment_key, args.host_machine_id, machine_id
                    )
                    save_credentials(token_file, machine_id, agent_token)
                    resp = client.post(
                        f"{base_url}/api/v1/metrics",
                        json=payload,
                        headers={"Authorization": f"Bearer {agent_token}"},
                    )
                resp.raise_for_status()
                backoff = 1.0
                print(
                    f"[ubuntu-agent] {machine_id} -> cpu={payload['cpu_percent']}% "
                    f"ram={payload['ram_percent']}% disk={payload['disk_percent']}% "
                    f"load1m={payload['load_avg_1m']}"
                )
            except Exception as exc:
                print(f"[ubuntu-agent] Post failed ({exc}); retrying in {backoff:.0f}s", file=sys.stderr)
                time.sleep(backoff)
                backoff = min(backoff * 2.0, 30.0)
                if args.once:
                    return 1
                continue

            if args.once:
                break
            time.sleep(args.interval)

    print("[ubuntu-agent] Stopped cleanly.")
    return 0


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="OpsGenie-Lite Ubuntu monitoring agent")
    # No baked-in address: the backend's IP depends on your network (e.g. the VirtualBox host-only IP)
    p.add_argument("--url", default=os.environ.get("OPSGENIE_URL"),
                   help="Backend URL, e.g. http://<HOST_IP>:8000 (or set OPSGENIE_URL)")
    p.add_argument("--enrollment-key", default=os.environ.get("ENROLLMENT_KEY", ""))
    p.add_argument("--interval", type=float, default=float(os.environ.get("AGENT_INTERVAL_SECONDS", "5")))
    p.add_argument("--disk-path", default=os.environ.get("AGENT_DISK_PATH", "/"))
    p.add_argument("--host-machine-id", default=os.environ.get("HOST_MACHINE_ID"))
    p.add_argument("--token-file", default=os.environ.get("AGENT_TOKEN_FILE", str(DEFAULT_TOKEN_FILE)))
    p.add_argument("--once", action="store_true", help="Send one metric sample and exit")
    args = p.parse_args()
    if not args.url:
        p.error("--url is required (or set OPSGENIE_URL), e.g. --url http://<HOST_IP>:8000")
    return args


if __name__ == "__main__":
    raise SystemExit(run_agent(parse_args()))
