"""Safety checks for explicitly approved, simulated actions only."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ACTION_CATALOG: dict[str, dict[str, Any]] = {
    "inspect_only": {
        "risk": "NONE",
        "read_only": True,
        "simulated_only": True,
        "reversible": True,
        "description": "Simulate a read-only diagnostic check; no command is run on a real machine.",
        "rollback": "No rollback required.",
    },
    "clear_temp_cache": {
        "risk": "LOW",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate clearing a cache; no real files or servers are changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "rotate_logs": {
        "risk": "LOW",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate log rotation; no real files or servers are changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "throttle_batch_job": {
        "risk": "MEDIUM",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate throttling a batch job; no real process or server is changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "restart_noncritical_service": {
        "risk": "MEDIUM",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate a service restart; no real service or server is changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "scale_worker_pool": {
        "risk": "MEDIUM",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate shifting server load; no real workload or server is changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "inspect_rack_cooling": {
        "risk": "NONE",
        "read_only": True,
        "simulated_only": True,
        "reversible": True,
        "description": "Record a simulated rack-cooling check; no facilities equipment is contacted or changed.",
        "rollback": "No rollback required.",
    },
    "raise_alert": {
        "risk": "NONE",
        "read_only": True,
        "simulated_only": True,
        "reversible": False,
        "description": "Record a simulated alert action; no page, notification, or ticket is sent or created.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "migrate_workload": {
        "risk": "MEDIUM",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate moving workloads; no real workload or server is changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "open_hardware_ticket": {
        "risk": "LOW",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Record a simulated repair recommendation; no service ticket is created.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
    "quarantine_noisy_pod": {
        "risk": "HIGH",
        "read_only": False,
        "simulated_only": True,
        "reversible": False,
        "description": "Simulate isolating a workload; no real workload or server is changed.",
        "rollback": "Rollback is not modeled; reset and re-inject a practice fault to retry.",
    },
}


@dataclass(frozen=True)
class SafetyDecision:
    allowed_to_execute: bool
    execution_mode: str  # "DRY_RUN_ONLY" | "SIMULATED_EXECUTION" | "BLOCKED"
    reason: str
    action_id: str
    risk: str
    blast_radius_pct: float
    requires_human_approval: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed_to_execute": self.allowed_to_execute,
            "execution_mode": self.execution_mode,
            "reason": self.reason,
            "action_id": self.action_id,
            "risk": self.risk,
            "blast_radius_pct": self.blast_radius_pct,
            "requires_human_approval": self.requires_human_approval,
        }


class SafetyEngine:
    """Evaluates proposed remediation plans against mode, allowlist, and blast radius."""

    def __init__(self, max_blast_radius_pct: float = 40.0) -> None:
        self.max_blast_radius_pct = max_blast_radius_pct

    def evaluate(
        self,
        settings: Any,
        store: Any,
        machine: dict[str, Any],
        action_id: str,
        human_approved: bool = False,
        actor: str = "remediation-agent",
        execution_target: str = "simulated",
    ) -> SafetyDecision:
        meta = ACTION_CATALOG.get(action_id)
        if meta is None:
            decision = SafetyDecision(
                allowed_to_execute=False,
                execution_mode="BLOCKED",
                reason=f"Action '{action_id}' is not in the Safety Engine allowlist.",
                action_id=action_id,
                risk="UNKNOWN",
                blast_radius_pct=100.0,
                requires_human_approval=True,
            )
            store.audit_log(actor, "safety_blocked_unknown_action", decision.to_dict())
            return decision

        all_machines = store.list_machines()
        known_ids = {m["machine_id"] for m in all_machines}
        total_machines = max(len(all_machines) + (0 if machine["machine_id"] in known_ids else 1), 1)
        # If this machine is a physical host with VM guests, blast radius includes its guests
        dependents = [
            m
            for m in all_machines
            if m.get("host_machine_id") == machine["machine_id"]
            and m.get("machine_id") != machine["machine_id"]
        ]
        affected_count = 1 + len(dependents)
        blast_pct = round(min(100.0, (affected_count / total_machines) * 100.0), 1)
        risk = meta["risk"]
        is_read_only = bool(meta.get("read_only", risk == "NONE"))
        is_simulated_action = bool(meta.get("simulated_only", True)) and execution_target == "simulated"
        data_source = machine.get("data_source", "REAL")
        mode = settings.operating_mode

        # Real-machine execution / infrastructure control is always blocked,
        # including explicit real targets, non-simulated actions, or legacy controlled mode on REAL servers.
        if not is_simulated_action or (mode == "controlled" and data_source != "SIMULATED"):
            decision = SafetyDecision(
                allowed_to_execute=False,
                execution_mode="BLOCKED",
                reason="Only simulated remediation is supported; real machine control is disabled.",
                action_id=action_id,
                risk=risk,
                blast_radius_pct=blast_pct,
                requires_human_approval=True,
            )
            store.audit_log(actor, "safety_blocked_real_machine_action", decision.to_dict())
            return decision

        if mode == "observe":
            decision = SafetyDecision(
                allowed_to_execute=False,
                execution_mode="DRY_RUN_ONLY",
                reason="OPERATING_MODE=observe: simulated actions are disabled; switch to simulate mode first.",
                action_id=action_id,
                risk=risk,
                blast_radius_pct=0.0 if is_read_only else blast_pct,
                requires_human_approval=True,
            )
            return decision

        if mode not in ("simulate", "controlled"):
            decision = SafetyDecision(
                allowed_to_execute=False,
                execution_mode="DRY_RUN_ONLY",
                reason="Switch the simulator to simulation mode before applying a simulated action.",
                action_id=action_id,
                risk=risk,
                blast_radius_pct=0.0 if is_read_only else blast_pct,
                requires_human_approval=True,
            )
            return decision

        if is_read_only:
            decision = SafetyDecision(
                allowed_to_execute=human_approved,
                execution_mode="SIMULATED_EXECUTION" if human_approved else "DRY_RUN_ONLY",
                reason=(
                    "Operator approval recorded for a read-only simulated check; no real machine was changed."
                    if human_approved
                    else "Operator approval is required before recording this simulated diagnostic action."
                ),
                action_id=action_id,
                risk="NONE",
                blast_radius_pct=0.0,
                requires_human_approval=not human_approved,
            )
            if human_approved:
                store.audit_log(actor, "safety_approved_simulated_action", decision.to_dict())
            return decision

        if blast_pct > self.max_blast_radius_pct and total_machines > 2 and risk == "HIGH":
            decision = SafetyDecision(
                allowed_to_execute=False,
                execution_mode="BLOCKED",
                reason=(
                    f"Blast radius {blast_pct}% exceeds safety cap {self.max_blast_radius_pct}% "
                    f"({affected_count}/{total_machines} machines affected)."
                ),
                action_id=action_id,
                risk=risk,
                blast_radius_pct=blast_pct,
                requires_human_approval=True,
            )
            store.audit_log(actor, "safety_blocked_blast_radius", decision.to_dict())
            return decision

        if not human_approved:
            return SafetyDecision(
                allowed_to_execute=False,
                execution_mode="DRY_RUN_ONLY",
                reason="Operator approval is required before applying a simulated action.",
                action_id=action_id,
                risk=risk,
                blast_radius_pct=blast_pct,
                requires_human_approval=True,
            )

        decision = SafetyDecision(
            allowed_to_execute=True,
            execution_mode="SIMULATED_EXECUTION",
            reason=(
                "Approved by an operator as a simulated action; no real machine will be modified."
                if data_source != "SIMULATED"
                else "Approved by an operator for a simulated server."
            ),
            action_id=action_id,
            risk=risk,
            blast_radius_pct=blast_pct,
            requires_human_approval=False,
        )
        store.audit_log(actor, "safety_approved_simulated_action", decision.to_dict())
        return decision
