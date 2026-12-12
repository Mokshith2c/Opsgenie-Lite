"""Incident memory: retrieves similar past incidents and runbooks for the triage agents.

Knowledge comes from two places:
  * datasets/historical_incidents.json  - synthetic seed history (data_source=SIMULATED)
  * resolved incidents the platform itself handled (store, status MITIGATED/RESOLVED)

Similarity = 0.65 * Jaccard(symptom tags) + 0.35 * numeric closeness of key metrics.
Pure Python (no embeddings / network) so retrieval is deterministic and explainable.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

DATASET_DIR = Path(__file__).resolve().parents[2] / "datasets"
HISTORY_PATH = DATASET_DIR / "historical_incidents.json"
RUNBOOK_PATH = DATASET_DIR / "runbooks.json"

# (key, scale) used for numeric closeness; missing on either side is ignored.
_NUMERIC = (
    ("temperature_c", 60.0),
    ("cpu_percent", 100.0),
    ("ram_percent", 100.0),
    ("disk_percent", 100.0),
    ("disk_io_errors", 50.0),
    ("fan_rpm", 9000.0),
)


def signature_tags(sym: dict[str, Any]) -> list[str]:
    """Convert raw symptoms into a canonical, comparable tag set."""
    tags: list[str] = []
    t = sym.get("temperature_c")
    if t is not None:
        if t >= 85:
            tags += ["temp_high", "temp_critical"]
        elif t >= 75:
            tags.append("temp_high")
    if (sym.get("cpu_percent") or 0) >= 80:
        tags.append("cpu_high")
    if (sym.get("ram_percent") or 0) >= 85:
        tags.append("ram_high")
    if (sym.get("disk_percent") or 0) >= 85:
        tags.append("disk_high")
    if (sym.get("disk_io_errors") or 0) >= 3:
        tags.append("io_errors")
    fan = sym.get("fan_rpm")
    if fan is not None:
        if fan < 800:
            tags.append("fan_stopped")
        elif fan >= 7000:
            tags.append("fan_max")
    if (sym.get("rack_peers_hot") or 0) >= 1:
        tags.append("rack_peers_hot")
    if sym.get("upstream_alerting"):
        tags.append("upstream_alerting")
    if (sym.get("downstream_alerting") or 0) >= 1:
        tags.append("downstream_alerting")
    if sym.get("host_contention"):
        tags.append("host_contention")
    if sym.get("net_spike"):
        tags.append("net_spike")
    return sorted(set(tags))


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def _numeric_similarity(a: dict[str, Any], b: dict[str, Any]) -> Optional[float]:
    parts = []
    for key, scale in _NUMERIC:
        x, y = a.get(key), b.get(key)
        if x is None or y is None:
            continue
        parts.append(1.0 - min(1.0, abs(float(x) - float(y)) / scale))
    return sum(parts) / len(parts) if parts else None


def live_incidents_from_store(store: Any, limit: int = 200) -> list[dict[str, Any]]:
    """Convert resolved/mitigated incidents handled by this platform into memory records."""
    out: list[dict[str, Any]] = []
    try:
        rows = store.list_incidents(limit=limit)
    except Exception:
        return out
    for inc in rows:
        if inc.get("status") not in ("MITIGATED", "RESOLVED") or not inc.get("symptoms"):
            continue
        plan = inc.get("remediation_plan", {})
        out.append(
            {
                "incident_id": inc["incident_id"],
                "category": inc.get("primary_category") or "unknown",
                "root_cause": inc.get("primary_cause", ""),
                "symptoms": inc["symptoms"],
                "actions_taken": [s["action_id"] for s in plan.get("steps", [])] or [plan.get("recommended_action")],
                "outcome": "resolved",
                "resolution_minutes": None,
                "source": "live",
            }
        )
    return out


class IncidentMemory:
    _default: Optional["IncidentMemory"] = None

    def __init__(
        self,
        incidents: Optional[list[dict[str, Any]]] = None,
        runbooks: Optional[dict[str, Any]] = None,
    ) -> None:
        self.incidents = incidents if incidents is not None else self._load(HISTORY_PATH, [])
        self.runbooks = runbooks if runbooks is not None else self._load(RUNBOOK_PATH, {})
        for inc in self.incidents:
            inc.setdefault("source", "historical")
            inc["_tags"] = set(inc.get("tags") or signature_tags(inc.get("symptoms", {})))

    @staticmethod
    def _load(path: Path, default: Any) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    @classmethod
    def default(cls) -> "IncidentMemory":
        if cls._default is None:
            cls._default = cls()
        return cls._default

    def find_similar(
        self,
        symptoms: dict[str, Any],
        k: int = 5,
        extra: Optional[list[dict[str, Any]]] = None,
        exclude_ids: Optional[set[str]] = None,
        jaccard_weight: float = 0.65,
    ) -> dict[str, Any]:
        query_tags = set(signature_tags(symptoms))
        excluded = exclude_ids or set()
        candidates = [inc for inc in self.incidents if inc.get("incident_id") not in excluded]
        for inc in extra or []:
            if inc.get("incident_id") in excluded:
                continue
            inc = dict(inc)
            inc["_tags"] = set(signature_tags(inc.get("symptoms", {})))
            candidates.append(inc)

        w_jac = float(jaccard_weight)
        w_num = 1.0 - w_jac
        scored = []
        for inc in candidates:
            jac = _jaccard(query_tags, inc["_tags"])
            num = _numeric_similarity(symptoms, inc.get("symptoms", {}))
            sim = jac if num is None else w_jac * jac + w_num * num
            scored.append((sim, inc))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[: max(1, k)]

        votes: dict[str, float] = defaultdict(float)
        for sim, inc in top:
            votes[inc["category"]] += sim
        total = sum(votes.values()) or 1.0
        category_votes = {c: round(v / total, 3) for c, v in sorted(votes.items(), key=lambda kv: -kv[1])}

        matches = [
            {
                "incident_id": inc["incident_id"],
                "similarity": round(sim, 3),
                "category": inc["category"],
                "root_cause": inc.get("root_cause", ""),
                "actions_taken": inc.get("actions_taken", []),
                "outcome": inc.get("outcome"),
                "resolution_minutes": inc.get("resolution_minutes"),
                "matched_tags": sorted(query_tags & inc["_tags"]),
                "source": inc.get("source", "historical"),
            }
            for sim, inc in top
        ]
        return {
            "query_tags": sorted(query_tags),
            "matches": matches,
            "category_votes": category_votes,
            "candidates_searched": len(candidates),
        }

    def get_runbook(self, category: str) -> dict[str, Any]:
        rb = self.runbooks.get(category)
        if not rb:
            return {"found": False, "category": category}
        return {"found": True, "category": category, **rb}
