"""Alert-fatigue reduction: collapse many raw alerts into a few probable-cause clusters.

Rules (applied to OPEN/ACKNOWLEDGED alerts):
  1. Rack thermal cluster  - hot machines in the same rack share one cooling domain -> one cluster
  2. Dependency cluster    - alerting machines connected through `depends_on` -> one cluster,
                             headed by the alerting node with no alerting upstream (probable origin)
  3. Everything else       - one cluster per machine
"""
from __future__ import annotations

from typing import Any

_SEV = {"INFO": 1, "WARNING": 2, "CRITICAL": 3}


def _is_thermal(alert: dict[str, Any]) -> bool:
    return str(alert.get("dedup_key", "")).startswith("threshold:temperature_c")


def group_alerts(store: Any) -> dict[str, Any]:
    alerts = store.list_alerts(status="OPEN", limit=5000) + store.list_alerts(status="ACKNOWLEDGED", limit=5000)
    machines = {m["machine_id"]: m for m in store.list_machines()}
    by_machine: dict[str, list[dict[str, Any]]] = {}
    for a in alerts:
        by_machine.setdefault(a["machine_id"], []).append(a)

    # union-find over alerting machines
    parent = {mid: mid for mid in by_machine}

    def find(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    reason: dict[str, str] = {}
    ids = list(by_machine)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            ma, mb = machines.get(a, {}), machines.get(b, {})
            if ma.get("rack") and ma.get("rack") == mb.get("rack") \
                    and any(_is_thermal(x) for x in by_machine[a]) and any(_is_thermal(x) for x in by_machine[b]):
                union(a, b)
                reason[find(a)] = "rack_thermal"
            elif b in (ma.get("depends_on") or []) or a in (mb.get("depends_on") or []):
                union(a, b)
                reason.setdefault(find(a), "dependency_chain")

    clusters: dict[str, list[str]] = {}
    for mid in ids:
        clusters.setdefault(find(mid), []).append(mid)

    out = []
    for root, members in clusters.items():
        cl_alerts = [a for mid in members for a in by_machine[mid]]
        kind = reason.get(root) or reason.get(find(members[0])) or ("single_machine" if len(members) == 1 else "related")
        origin = None
        if kind == "dependency_chain":
            member_set = set(members)
            for mid in members:
                ups = [u for u in (machines.get(mid, {}).get("depends_on") or []) if u in member_set]
                if not ups:
                    origin = machines[mid]["hostname"]
                    break
        elif kind == "rack_thermal":
            origin = f"{machines[members[0]].get('rack')} cooling"
        sev = max((a["severity"] for a in cl_alerts), key=lambda s: _SEV.get(s, 0))
        out.append(
            {
                "cluster_id": f"cl-{root}",
                "kind": kind,
                "probable_origin": origin,
                "severity": sev,
                "machines": sorted(machines[m]["hostname"] for m in members if m in machines),
                "alert_count": len(cl_alerts),
                "alert_titles": [a["title"] for a in cl_alerts][:6],
            }
        )
    out.sort(key=lambda c: (-_SEV.get(c["severity"], 0), -c["alert_count"]))
    return {
        "raw_alert_count": len(alerts),
        "cluster_count": len(out),
        "noise_reduction_pct": round(100.0 * (1 - len(out) / len(alerts)), 1) if alerts else 0.0,
        "clusters": out,
    }
