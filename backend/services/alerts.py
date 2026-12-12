"""Threshold and rolling-baseline alerts with deduplication and auto-resolution."""
from __future__ import annotations

from datetime import datetime
from statistics import median
from typing import Any, Optional

from ..database.store import new_id, utcnow
from .health import LABELS, resolve_machine_thresholds

_SEVERITY_RANK = {"INFO": 1, "WARNING": 2, "CRITICAL": 3}


class AlertService:
    """Stateful alert evaluator with deduplication and hysteresis auto-resolve."""

    def __init__(self, resolve_after_clean: int = 2, baseline_confirm_samples: int = 2) -> None:
        self.resolve_after_clean = resolve_after_clean
        self.baseline_confirm_samples = max(1, baseline_confirm_samples)
        self._baseline_streak: dict[str, int] = {}

    def _upsert_alert(
        self,
        store: Any,
        machine: dict[str, Any],
        dedup_key: str,
        severity: str,
        source: str,
        title: str,
        description: str,
        reasons: list[str],
        snapshot: dict[str, Any],
        now: datetime,
    ) -> dict[str, Any]:
        mid = machine["machine_id"]
        existing = store.find_active_alert(mid, dedup_key)
        if existing:
            new_sev = (
                severity
                if _SEVERITY_RANK[severity] > _SEVERITY_RANK[existing["severity"]]
                else existing["severity"]
            )
            patch = {
                "severity": new_sev,
                "title": title,
                "description": description,
                "reasons": reasons,
                "metric_snapshot": snapshot,
                "updated_at": now,
                "occurrence_count": int(existing.get("occurrence_count", 1)) + 1,
                "clean_streak": 0,
            }
            return store.update_alert(existing["alert_id"], patch)

        doc = {
            "alert_id": new_id("al"),
            "machine_id": mid,
            "hostname": machine["hostname"],
            "data_source": machine["data_source"],
            "dedup_key": dedup_key,
            "severity": severity,
            "source": source,
            "title": title,
            "description": description,
            "reasons": reasons,
            "metric_snapshot": snapshot,
            "status": "OPEN",
            "occurrence_count": 1,
            "clean_streak": 0,
            "created_at": now,
            "updated_at": now,
            "acknowledged_at": None,
            "resolved_at": None,
        }
        store.create_alert(doc)
        store.audit_log(
            "alert-engine",
            "alert_opened",
            {"alert_id": doc["alert_id"], "machine_id": mid, "severity": severity, "dedup_key": dedup_key},
        )
        return doc

    def _maybe_auto_resolve(
        self,
        store: Any,
        machine_id: str,
        active_keys: set[str],
        now: datetime,
    ) -> list[dict[str, Any]]:
        resolved: list[dict[str, Any]] = []
        open_alerts = store.list_alerts(status="OPEN", machine_id=machine_id, limit=50)
        for alert in open_alerts:
            if alert["dedup_key"] in active_keys or alert["dedup_key"] == "offline":
                continue
            streak = int(alert.get("clean_streak", 0)) + 1
            if streak >= self.resolve_after_clean:
                updated = store.update_alert(
                    alert["alert_id"],
                    {
                        "status": "RESOLVED",
                        "clean_streak": streak,
                        "resolved_at": now,
                        "updated_at": now,
                    },
                )
                store.audit_log(
                    "alert-engine",
                    "alert_auto_resolved",
                    {"alert_id": alert["alert_id"], "machine_id": machine_id, "dedup_key": alert["dedup_key"]},
                )
                if updated:
                    resolved.append(updated)
            else:
                store.update_alert(alert["alert_id"], {"clean_streak": streak, "updated_at": now})
        return resolved

    def evaluate_sample(
        self,
        store: Any,
        machine: dict[str, Any],
        sample: dict[str, Any],
        anomaly_result: dict[str, Any],
        now: Optional[datetime] = None,
        history: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """Inspect thresholds, recent baseline, and network rate before updating alerts."""
        now = now or utcnow()
        mid = machine["machine_id"]
        snapshot = {
            "cpu_percent": sample.get("cpu_percent"),
            "ram_percent": sample.get("ram_percent"),
            "disk_percent": sample.get("disk_percent"),
            "net_sent_per_sec": sample.get("net_sent_per_sec"),
            "net_recv_per_sec": sample.get("net_recv_per_sec"),
            "temperature_c": sample.get("temperature_c"),
            "fan_rpm": sample.get("fan_rpm"),
            "disk_io_errors": sample.get("disk_io_errors"),
            "anomaly_score": anomaly_result.get("anomaly_score"),
            "max_abs_z": anomaly_result.get("max_abs_z"),
        }

        triggered_keys: set[str] = set()
        opened_or_updated: list[dict[str, Any]] = []
        cfg = resolve_machine_thresholds(machine)

        # 1. Transparent rule-based resource alerts with hysteresis (clear < warn < crit)
        for key, (warn, crit, clear) in cfg["metrics"].items():
            val = sample.get(key)
            if val is None:
                continue
            label = LABELS[key]
            dedup = f"threshold:{key}"
            existing = store.find_active_alert(mid, dedup)
            if val >= crit:
                triggered_keys.add(dedup)
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        "CRITICAL",
                        "threshold",
                        f"Critical {label} usage on {machine['hostname']} ({val:.1f}%)",
                        f"{label} reached {val:.1f}%, exceeding critical threshold {crit:g}%.",
                        [f"{label} at {val:.1f}% (>= {crit:g}%)"],
                        snapshot,
                        now,
                    )
                )
            elif val >= warn:
                triggered_keys.add(dedup)
                held_crit = existing is not None and existing["severity"] == "CRITICAL"
                desc = (
                    f"{label} is at {val:.1f}% (warning band >= {warn:g}%); CRITICAL alert held until < {clear:g}%."
                    if held_crit
                    else f"{label} reached {val:.1f}%, exceeding warning threshold {warn:g}%."
                )
                reasons = (
                    [f"{label} at {val:.1f}% (warning band >= {warn:g}%, holding CRITICAL until < {clear:g}%)"]
                    if held_crit
                    else [f"{label} at {val:.1f}% (>= {warn:g}%)"]
                )
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        "WARNING",
                        "threshold",
                        f"Elevated {label} usage on {machine['hostname']} ({val:.1f}%)"
                        if not held_crit
                        else existing["title"],
                        desc,
                        reasons,
                        snapshot,
                        now,
                    )
                )
            elif existing is not None and val >= clear:
                triggered_keys.add(dedup)
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        existing["severity"],
                        "threshold",
                        existing["title"],
                        f"{label} at {val:.1f}% remains in hysteresis band (>= {clear:g}%, clears below {clear:g}%).",
                        [f"{label} at {val:.1f}% (hysteresis hold until < {clear:g}%)"],
                        snapshot,
                        now,
                    )
                )

        # 1b. Hardware sensor alerts (temperature, disk I/O errors); skipped if sensor unavailable
        for key, (warn, crit, clear, label, unit) in cfg["sensors"].items():
            val = sample.get(key)
            if val is None:
                continue
            shown = f"{val:.1f}{unit}" if unit else f"{val:.0f}"
            clear_shown = f"{clear:g}{unit}" if unit else f"{clear:g}"
            dedup = f"threshold:{key}"
            existing = store.find_active_alert(mid, dedup)
            if val >= crit or val >= warn:
                sev, limit = ("CRITICAL", crit) if val >= crit else ("WARNING", warn)
                held_crit = sev == "WARNING" and existing is not None and existing["severity"] == "CRITICAL"
                triggered_keys.add(dedup)
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        sev,
                        "threshold",
                        existing["title"]
                        if held_crit
                        else f"{'Critical' if sev == 'CRITICAL' else 'Elevated'} {label} on {machine['hostname']} ({shown})",
                        (
                            f"{label} at {shown} (warning band >= {limit:g}); CRITICAL alert held until < {clear_shown}."
                            if held_crit
                            else f"{label} reached {shown}, exceeding {sev.lower()} threshold {limit:g}."
                        ),
                        [
                            f"{label} at {shown} (holding CRITICAL until < {clear_shown})"
                            if held_crit
                            else f"{label} at {shown} (>= {limit:g})"
                        ],
                        snapshot,
                        now,
                    )
                )
            elif existing is not None and val >= clear:
                triggered_keys.add(dedup)
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        existing["severity"],
                        "threshold",
                        existing["title"],
                        f"{label} at {shown} remains in hysteresis band (>= {clear_shown}, clears below {clear_shown}).",
                        [f"{label} at {shown} (hysteresis hold until < {clear_shown})"],
                        snapshot,
                        now,
                    )
                )

        # A sustained network-rate jump is useful even when CPU and memory look normal.
        prior = (history or [])[-20:]
        net_cfg = cfg["network"]
        for key, label in (
            ("net_sent_per_sec", "outbound network rate"),
            ("net_recv_per_sec", "inbound network rate"),
        ):
            prior_values = [float(row[key]) for row in prior if row.get(key) is not None]
            value = sample.get(key)
            if value is None or len(prior_values) < 10:
                continue
            typical = median(prior_values)
            if typical <= 0:
                continue
            ratio = float(value) / typical
            dedup = f"network:{key}"
            existing = store.find_active_alert(mid, dedup)
            if ratio >= net_cfg["spike_ratio"]:
                triggered_keys.add(dedup)
                sev = "CRITICAL" if ratio >= net_cfg["crit_ratio"] else "WARNING"
                shown = f"{float(value):,.0f} bytes/sec"
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        sev,
                        "network_rate",
                        f"High {label} on {machine['hostname']}",
                        f"{label.capitalize()} reached {shown}, about {ratio:.1f} times its recent typical rate.",
                        [f"Recent typical rate: {typical:,.0f} bytes/sec.", f"Current rate: {shown}."],
                        snapshot,
                        now,
                    )
                )
            elif existing is not None and ratio >= net_cfg["clear_ratio"]:
                triggered_keys.add(dedup)
                shown = f"{float(value):,.0f} bytes/sec"
                opened_or_updated.append(
                    self._upsert_alert(
                        store,
                        machine,
                        dedup,
                        existing["severity"],
                        "network_rate",
                        existing["title"],
                        f"{label.capitalize()} at {shown} ({ratio:.1f}x typical) remains in hysteresis band (< {net_cfg['clear_ratio']:.1f}x to clear).",
                        [f"Recent typical rate: {typical:,.0f} bytes/sec.", f"Hysteresis hold at {ratio:.1f}x."],
                        snapshot,
                        now,
                    )
                )

        # Baseline deviations are rule-based and must persist before they create an alert.
        baseline_hit = (
            anomaly_result.get("baseline_ready")
            and anomaly_result.get("is_anomaly")
            and float(anomaly_result.get("max_abs_z") or 0.0) >= 3.5
        )
        streak = self._baseline_streak.get(mid, 0) + 1 if baseline_hit else 0
        self._baseline_streak[mid] = streak
        if baseline_hit and streak >= self.baseline_confirm_samples:
            max_z = float(anomaly_result.get("max_abs_z") or 0.0)
            dedup = "baseline:deviation"
            triggered_keys.add(dedup)
            sev = "CRITICAL" if max_z >= 5.0 else "WARNING"
            opened_or_updated.append(
                self._upsert_alert(
                    store,
                    machine,
                    dedup,
                    sev,
                    "rolling_baseline",
                    f"Unusual reading pattern on {machine['hostname']}",
                    f"One or more readings differ from this server's recent pattern (largest deviation {max_z:.1f} standard units).",
                    list(anomaly_result.get("reasons", [])),
                    snapshot,
                    now,
                )
            )

        resolved = self._maybe_auto_resolve(store, mid, triggered_keys, now)
        return {"active": opened_or_updated, "resolved": resolved}

    def acknowledge(self, store: Any, alert_id: str, actor: str = "operator") -> Optional[dict[str, Any]]:
        alert = store.get_alert(alert_id)
        if not alert:
            return None
        now = utcnow()
        updated = store.update_alert(
            alert_id, {"status": "ACKNOWLEDGED", "acknowledged_at": now, "updated_at": now}
        )
        store.audit_log(actor, "alert_acknowledged", {"alert_id": alert_id})
        return updated

    def resolve(self, store: Any, alert_id: str, actor: str = "operator") -> Optional[dict[str, Any]]:
        alert = store.get_alert(alert_id)
        if not alert:
            return None
        now = utcnow()
        updated = store.update_alert(
            alert_id, {"status": "RESOLVED", "resolved_at": now, "updated_at": now}
        )
        store.audit_log(actor, "alert_resolved", {"alert_id": alert_id})
        return updated

    def reopen(self, store: Any, alert_id: str, status: str = "OPEN",
               actor: str = "operator") -> Optional[dict[str, Any]]:
        """Undo a manual resolve: restore the alert's previous active status."""
        alert = store.get_alert(alert_id)
        if not alert:
            return None
        if alert.get("status") != "RESOLVED":
            return alert
        updated = store.update_alert(
            alert_id, {"status": status, "resolved_at": None, "updated_at": utcnow()}
        )
        store.audit_log(actor, "alert_reopened", {"alert_id": alert_id, "status": status})
        return updated
