"""Phase 7 Data-Center Simulator (strictly tagged data_source='SIMULATED').

Simulates a 5-node tiered topology (web -> api -> db/cache + worker) with
realistic baseline workloads, fault injection, cascading degradation, and
Safety-Engine-gated simulated remediation.
"""
from __future__ import annotations

import asyncio
import functools
import logging
import math
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Optional
import numpy as np

from ..database.store import utcnow
from ..security.auth import hash_token, new_agent_token
from ..security.safety import ACTION_CATALOG
from ..services.ingestion import process_metric_sample

logger = logging.getLogger(__name__)

SIM_TOPOLOGY: list[dict[str, Any]] = [
    {"machine_id": "sim-web-01", "hostname": "sim-web-01", "role": "frontend", "rack": "rack-a", "depends_on": ["sim-api-01"], "base_cpu": 24.0, "base_ram": 40.0, "base_disk": 42.0},
    {"machine_id": "sim-api-01", "hostname": "sim-api-01", "role": "api", "rack": "rack-a", "depends_on": ["sim-db-01", "sim-cache-01"], "base_cpu": 32.0, "base_ram": 48.0, "base_disk": 46.0},
    {"machine_id": "sim-db-01", "hostname": "sim-db-01", "role": "database", "rack": "rack-b", "depends_on": [], "base_cpu": 36.0, "base_ram": 58.0, "base_disk": 62.0},
    {"machine_id": "sim-cache-01", "hostname": "sim-cache-01", "role": "cache", "rack": "rack-b", "depends_on": [], "base_cpu": 18.0, "base_ram": 52.0, "base_disk": 35.0},
    {"machine_id": "sim-worker-01", "hostname": "sim-worker-01", "role": "worker", "rack": "rack-c", "depends_on": ["sim-db-01"], "base_cpu": 28.0, "base_ram": 44.0, "base_disk": 50.0},
]

VALID_FAULTS = {
    "cpu_saturation",
    "memory_leak",
    "disk_pressure",
    "network_congestion",
    "cascading_db_slowdown",
    "cooling_failure",  # simulator-only: requires rack assignment + temperature_c + fan_rpm sensors
    "fan_failure",      # simulator-only: requires fan_rpm + temperature_c sensors
    "disk_failing",     # simulator-only unless agent exposes SMART/kernel disk_io_errors
}

SIMULATOR_ONLY_FAULTS = {"cooling_failure", "fan_failure", "disk_failing"}

# Node where each fault is most representative; served to the UI so it is not duplicated there.
FAULT_DEFAULT_TARGETS: dict[str, str] = {
    "cooling_failure": "sim-web-01",
    "cascading_db_slowdown": "sim-db-01",
    "fan_failure": "sim-worker-01",
    "disk_failing": "sim-db-01",
    "cpu_saturation": "sim-api-01",
    "memory_leak": "sim-cache-01",
    "disk_pressure": "sim-worker-01",
    "network_congestion": "sim-web-01",
}

# Which remediation actions genuinely fix (clear) or only mitigate each fault in simulation.
FAULT_FIXED_BY: dict[str, set[str]] = {
    "cpu_saturation": {"throttle_batch_job", "scale_worker_pool", "migrate_workload"},
    "memory_leak": {"restart_noncritical_service", "clear_temp_cache"},
    "disk_pressure": {"rotate_logs", "clear_temp_cache"},
    "network_congestion": {"throttle_batch_job", "scale_worker_pool", "quarantine_noisy_pod"},
    "cascading_db_slowdown": {"throttle_batch_job", "scale_worker_pool", "restart_noncritical_service", "quarantine_noisy_pod"},
    "cooling_failure": {"open_hardware_ticket"},
    "fan_failure": {"open_hardware_ticket"},
    "disk_failing": {"open_hardware_ticket"},
}
FAULT_MITIGATED_BY: dict[str, set[str]] = {
    "cooling_failure": {"migrate_workload"},
    "fan_failure": {"migrate_workload"},
    "disk_failing": {"migrate_workload"},
}


def _rack_of(machine_id: str) -> Optional[str]:
    for n in SIM_TOPOLOGY:
        if n["machine_id"] == machine_id:
            return n["rack"]
    return None


def _locked(method):
    """Serialize simulator state changes: ticks run in a worker thread while API calls run in others."""
    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapper


@dataclass
class ActiveFault:
    fault_type: str
    target_machine_id: str
    intensity: float = 1.0
    ticks_elapsed: int = 0
    mitigated: bool = False  # workload moved away: heat/load generation roughly halved


class DataCenterSimulator:
    """Manages simulated nodes, fault states, and periodic or manual stepping."""

    def __init__(self, seed: int = 7) -> None:
        self._rng = np.random.default_rng(seed)
        self.tick_count: int = 0
        self.running: bool = False
        self.interval_seconds: float = 3.0
        self.active_faults: dict[str, ActiveFault] = {}
        self.net_totals: dict[str, list[int]] = {
            n["machine_id"]: [1_000_000, 2_000_000] for n in SIM_TOPOLOGY
        }
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.RLock()

    @_locked
    def ensure_nodes_registered(self, store: Any) -> list[dict[str, Any]]:
        nodes: list[dict[str, Any]] = []
        for spec in SIM_TOPOLOGY:
            mid = spec["machine_id"]
            existing = store.get_machine(mid)
            if existing is None:
                doc = {
                    "machine_id": mid,
                    "hostname": spec["hostname"],
                    "os_name": f"Simulated Linux ({spec['role']})",
                    "platform": "simulated",
                    "data_source": "SIMULATED",
                    "host_machine_id": None,
                    "rack": spec["rack"],
                    "role": spec["role"],
                    "depends_on": spec["depends_on"],
                    "token_hash": hash_token(new_agent_token()),
                    "registered_at": utcnow(),
                    "last_seen": None,
                }
                store.create_machine(doc)
                nodes.append(doc)
            else:
                nodes.append(existing)
        return nodes

    @_locked
    def inject_fault(self, target_machine_id: str, fault_type: str, intensity: float = 1.0) -> dict[str, Any]:
        if fault_type not in VALID_FAULTS:
            raise ValueError(f"Unsupported fault_type '{fault_type}'. Choose from {sorted(VALID_FAULTS)}")
        known = {n["machine_id"] for n in SIM_TOPOLOGY}
        if target_machine_id not in known:
            raise ValueError(f"Unknown simulated node '{target_machine_id}'")
        fault = ActiveFault(
            fault_type=fault_type,
            target_machine_id=target_machine_id,
            intensity=max(0.3, min(2.0, float(intensity))),
        )
        self.active_faults[target_machine_id] = fault
        return {
            "target_machine_id": target_machine_id,
            "fault_type": fault_type,
            "intensity": fault.intensity,
            "rack": _rack_of(target_machine_id),
        }

    @_locked
    def clear_fault(self, target_machine_id: str) -> bool:
        return self.active_faults.pop(target_machine_id, None) is not None

    @_locked
    def reset(self) -> None:
        self.active_faults.clear()

    def _synthesize_sample(self, spec: dict[str, Any], ts) -> dict[str, Any]:
        mid = spec["machine_id"]
        wave = 3.5 * math.sin((self.tick_count + len(mid)) / 5.0)
        cpu = spec["base_cpu"] + wave + float(self._rng.normal(0, 2.0))
        ram = spec["base_ram"] + 1.0 * math.cos(self.tick_count / 7.0) + float(self._rng.normal(0, 0.8))
        disk = spec["base_disk"] + float(self._rng.normal(0, 0.2))
        net_s = 18000.0 + float(self._rng.normal(0, 2500))
        net_r = 32000.0 + float(self._rng.normal(0, 3500))
        top_proc = f"{spec['role']}-srv"
        cpu_ambient = cpu
        # Thermal model: ambient + load-dependent heat; fans track temperature
        temp = 33.0 + 0.16 * cpu + float(self._rng.normal(0, 0.6))
        fan_rpm = 3800.0 + 18.0 * cpu + float(self._rng.normal(0, 60))
        io_errors = 0

        # Rack-wide cooling failure affects every node in the same rack
        for f in self.active_faults.values():
            if f.fault_type != "cooling_failure":
                continue
            if _rack_of(f.target_machine_id) != spec["rack"]:
                continue
            damp = 0.5 if f.mitigated else 1.0
            rise = min(46.0, max(f.ticks_elapsed, 1) * 3.4 * f.intensity) * damp
            temp += rise * (1.12 if mid == f.target_machine_id else 0.9)
            fan_rpm = min(9200.0, fan_rpm + max(f.ticks_elapsed, 1) * 380.0)  # fans pinned high
            cpu += min(30.0, f.ticks_elapsed * 1.6 * f.intensity) * damp * (1.0 if mid == f.target_machine_id else 0.35)

        fault = self.active_faults.get(mid)
        if fault:
            fault.ticks_elapsed += 1
            k = fault.intensity
            if fault.fault_type == "cpu_saturation":
                cpu = 89.0 + min(9.5, 4.0 * k) + float(self._rng.normal(0, 1.5))
                top_proc = "compute-worker"
            elif fault.fault_type == "memory_leak":
                ram = min(98.5, spec["base_ram"] + fault.ticks_elapsed * 4.5 * k)
                cpu += 10.0 * k
                top_proc = "cache-allocator"
            elif fault.fault_type == "disk_pressure":
                disk = min(98.5, spec["base_disk"] + fault.ticks_elapsed * 4.0 * k)
                top_proc = "journal-writer"
            elif fault.fault_type == "network_congestion":
                net_s *= 12.0 * k
                net_r *= 14.0 * k
                cpu += 18.0 * k
                top_proc = "ingress-proxy"
            elif fault.fault_type == "cascading_db_slowdown":
                cpu = min(99.0, 88.0 * k + float(self._rng.normal(0, 2.0)))
                ram = min(96.0, spec["base_ram"] + 26.0 * k)
                top_proc = "postgres-sim"
            elif fault.fault_type == "fan_failure":
                damp = 0.5 if fault.mitigated else 1.0
                fan_rpm = max(0.0, 3800.0 - fault.ticks_elapsed * 900.0)
                temp += min(48.0, fault.ticks_elapsed * 4.2 * k) * damp
                cpu += min(35.0, fault.ticks_elapsed * 2.5 * k) * damp
                top_proc = "app-workload"
            elif fault.fault_type == "disk_failing":
                damp = 0.5 if fault.mitigated else 1.0
                io_errors = int(fault.ticks_elapsed * 2 * k)
                cpu += min(14.0, fault.ticks_elapsed * 1.2 * k) * damp  # I/O wait
                net_s *= 0.7
                top_proc = "kworker/io"

        # Propagate cascading_db_slowdown to dependent services (api, web, worker)
        db_fault = self.active_faults.get("sim-db-01")
        if db_fault and db_fault.fault_type == "cascading_db_slowdown" and "sim-db-01" in spec["depends_on"]:
            cpu += 38.0 * db_fault.intensity
            ram += 20.0 * db_fault.intensity
            net_r *= 3.5

        if "sim-api-01" in spec["depends_on"] and db_fault and db_fault.fault_type == "cascading_db_slowdown":
            cpu += 28.0 * db_fault.intensity
            net_s *= 2.5

        cpu = round(float(np.clip(cpu, 1.0, 99.8)), 2)
        # Extra CPU load from faults also generates heat (coupling to the thermal model)
        temp += 0.16 * (cpu - cpu_ambient)
        fan_rpm += 18.0 * (cpu - cpu_ambient)
        ram = round(float(np.clip(ram, 5.0, 99.5)), 2)
        disk = round(float(np.clip(disk, 5.0, 99.5)), 2)
        net_s = round(max(100.0, net_s), 2)
        net_r = round(max(100.0, net_r), 2)

        self.net_totals[mid][0] += int(net_s * 5)
        self.net_totals[mid][1] += int(net_r * 5)

        return {
            "timestamp": ts,
            "cpu_percent": cpu,
            "ram_percent": ram,
            "disk_percent": disk,
            "net_bytes_sent": self.net_totals[mid][0],
            "net_bytes_recv": self.net_totals[mid][1],
            "net_sent_per_sec": net_s,
            "net_recv_per_sec": net_r,
            "uptime_seconds": 86400 + self.tick_count * 5,
            "load_avg_1m": round(cpu / 22.0, 2),
            "temperature_c": round(float(np.clip(temp, 20.0, 110.0)), 1),
            "fan_rpm": round(float(max(0.0, fan_rpm)), 0),
            "disk_io_errors": int(io_errors),
            "top_cpu_processes": [
                {"name": top_proc, "pid": 1001, "cpu_percent": round(cpu * 0.65, 2), "memory_percent": round(ram * 0.35, 2)},
                {"name": "systemd", "pid": 1, "cpu_percent": 1.2, "memory_percent": 1.8},
            ],
            "top_mem_processes": [
                {"name": top_proc, "pid": 1001, "cpu_percent": round(cpu * 0.65, 2), "memory_percent": round(ram * 0.55, 2)},
            ],
        }

    @_locked
    def step(
        self,
        store: Any,
        detector: Any,
        alert_service: Any,
        live_hub: Any = None,
        steps: int = 1,
        backfill_interval_sec: int = 5,
    ) -> dict[str, Any]:
        """Advance the simulated data center by `steps` ticks."""
        nodes = {m["machine_id"]: m for m in self.ensure_nodes_registered(store)}
        base_now = utcnow()
        last_alerts: list[dict[str, Any]] = []

        for s_idx in range(steps):
            self.tick_count += 1
            # When stepping multiple ticks at once (e.g. warmup), space timestamps chronologically
            offset = (steps - 1 - s_idx) * backfill_interval_sec
            ts = base_now - timedelta(seconds=offset)
            for spec in SIM_TOPOLOGY:
                machine = nodes[spec["machine_id"]]
                sample = self._synthesize_sample(spec, ts)
                res = process_metric_sample(
                    store, detector, alert_service, machine, sample, live_hub=live_hub, now=ts
                )
                last_alerts.extend(res["alerts"]["active"])

        if live_hub is not None:
            live_hub.broadcast_sync("simulator", self.status())

        return {
            "tick_count": self.tick_count,
            "steps_executed": steps,
            "active_faults": [
                {"machine_id": f.target_machine_id, "fault_type": f.fault_type, "intensity": f.intensity, "ticks_elapsed": f.ticks_elapsed}
                for f in self.active_faults.values()
            ],
            "alerts_triggered": len(last_alerts),
        }

    @_locked
    def apply_remediation(
        self,
        machine_id: str,
        action_id: str,
        settings: Any,
        store: Any,
        safety: Any,
        human_approved: bool = False,
        actor: str = "operator",
        incident_id: Optional[str] = None,
        execution_target: str = "simulated",
    ) -> dict[str, Any]:
        """Execute a simulated remediation ONLY if SafetyEngine permits it and audit write succeeds."""
        machine = store.get_machine(machine_id)
        if not machine:
            raise ValueError(f"Unknown machine '{machine_id}'")
        now = utcnow()
        try:
            decision = safety.evaluate(
                settings,
                store,
                machine,
                action_id,
                human_approved=human_approved,
                actor=actor,
                execution_target=execution_target,
            )
        except Exception as exc:
            msg = f"Action blocked: audit log write failed ({type(exc).__name__})."
            return {
                "executed": False,
                "audit_failed": True,
                "safety_decision": {
                    "allowed_to_execute": False,
                    "execution_mode": "BLOCKED",
                    "reason": msg,
                    "action_id": action_id,
                    "risk": "UNKNOWN",
                    "blast_radius_pct": 100.0,
                    "requires_human_approval": True,
                },
                "message": msg,
            }

        if not decision.allowed_to_execute:
            audit_decision = "BLOCKED" if decision.execution_mode == "BLOCKED" else "REJECTED"
            exec_status = "BLOCKED" if decision.execution_mode == "BLOCKED" else "NOT_EXECUTED"
            try:
                if hasattr(store, "record_simulator_audit"):
                    store.record_simulator_audit(
                        {
                            "ts": now,
                            "incident_id": incident_id,
                            "machine_id": machine_id,
                            "data_source": machine.get("data_source"),
                            "proposed_action": action_id,
                            "decision": audit_decision,
                            "execution_status": exec_status,
                            "safety_execution_mode": decision.execution_mode,
                            "actor": actor,
                            "reason": decision.reason,
                        }
                    )
                if decision.execution_mode != "BLOCKED":
                    store.audit_log(
                        actor,
                        "simulator_action_rejected",
                        {"machine_id": machine_id, "action_id": action_id, "incident_id": incident_id, "reason": decision.reason},
                    )
            except Exception:
                pass
            return {
                "executed": False,
                "safety_decision": decision.to_dict(),
                "message": decision.reason,
            }

        is_simulated_action = bool(ACTION_CATALOG.get(action_id, {}).get("simulated_only", True)) and execution_target == "simulated"
        if is_simulated_action:
            # Determine effect before mutating state so audit failure fails closed cleanly.
            is_sim = machine.get("data_source") == "SIMULATED"
            fault = self.active_faults.get(machine_id) if is_sim else None
            would_clear = bool(fault is not None and action_id in FAULT_FIXED_BY.get(fault.fault_type, set()))
            would_mitigate = bool(
                fault is not None and not would_clear and action_id in FAULT_MITIGATED_BY.get(fault.fault_type, set())
            )
            try:
                if hasattr(store, "record_simulator_audit"):
                    store.record_simulator_audit(
                        {
                            "ts": now,
                            "incident_id": incident_id,
                            "machine_id": machine_id,
                            "data_source": machine.get("data_source"),
                            "proposed_action": action_id,
                            "decision": "APPROVED",
                            "execution_status": "EXECUTED",
                            "safety_execution_mode": decision.execution_mode,
                            "actor": actor,
                            "reason": decision.reason,
                            "fault_cleared": would_clear,
                            "fault_mitigated": would_mitigate,
                        }
                    )
                store.audit_log(
                    "datacenter-simulator",
                    "simulated_remediation_executed",
                    {
                        "machine_id": machine_id,
                        "action_id": action_id,
                        "incident_id": incident_id,
                        "fault_cleared": would_clear,
                        "fault_mitigated": would_mitigate,
                    },
                )
            except Exception as exc:
                msg = f"Simulator action blocked fail-closed: audit log write failed ({type(exc).__name__})."
                blocked_decision = {
                    **decision.to_dict(),
                    "allowed_to_execute": False,
                    "execution_mode": "BLOCKED",
                    "reason": msg,
                }
                return {
                    "executed": False,
                    "audit_failed": True,
                    "safety_decision": blocked_decision,
                    "message": msg,
                }

            cleared = mitigated = False
            if fault is not None:
                if would_clear:
                    cleared = self.clear_fault(machine_id)
                elif would_mitigate:
                    fault.mitigated = mitigated = True
            return {
                "executed": True,
                "fault_cleared": cleared,
                "fault_mitigated": mitigated,
                "effective": cleared or mitigated,
                "safety_decision": decision.to_dict(),
                "message": (
                    f"Simulated '{action_id}' recorded for {machine_id}; no real service or server was modified."
                    if not is_sim
                    else f"Simulated '{action_id}' on {machine_id}"
                    + ("; fault cleared." if cleared else "; fault mitigated." if mitigated else "; no change to the active fault.")
                ),
            }

        return {
            "executed": False,
            "safety_decision": decision.to_dict(),
            "message": "Real machine actions are disabled; no command or control was sent.",
        }

    async def _loop(self, app_state: Any) -> None:
        while self.running:
            try:
                # Run the blocking tick (store/DB I/O, detection) in a worker thread so the
                # event loop keeps serving WebSockets and async requests.
                await asyncio.to_thread(
                    self.step,
                    app_state.store,
                    app_state.detector,
                    app_state.alert_service,
                    live_hub=app_state.live_hub,
                    steps=1,
                )
            except Exception:
                logger.exception("Simulator tick failed")
            await asyncio.sleep(self.interval_seconds)

    def start(self, app_state: Any, interval_seconds: float = 3.0) -> None:
        self.ensure_nodes_registered(app_state.store)
        self.interval_seconds = max(1.0, float(interval_seconds))
        if not self.running:
            self.running = True
            self._task = asyncio.create_task(self._loop(app_state))

    def stop(self) -> None:
        self.running = False
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "tick_count": self.tick_count,
            "interval_seconds": self.interval_seconds,
            "topology": SIM_TOPOLOGY,
            "active_faults": [
                {
                    "machine_id": f.target_machine_id,
                    "fault_type": f.fault_type,
                    "intensity": f.intensity,
                    "ticks_elapsed": f.ticks_elapsed,
                }
                for f in self.active_faults.values()
            ],
            "available_faults": sorted(VALID_FAULTS),
            "fault_default_targets": dict(FAULT_DEFAULT_TARGETS),
        }
