"""Storage layer with two interchangeable backends:
- MongoStore: persistent (default). Creates indexes and a TTL retention index.
- MemoryStore: non-persistent fallback for tests / when MongoDB is unavailable.
Both expose the same methods so the API never depends on the backend."""
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit
import functools
import threading
import uuid


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_machine_id() -> str:
    return "m-" + uuid.uuid4().hex[:12]


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


def _synchronized(cls):
    """Guard every public MemoryStore method with one re-entrant lock (API threads + simulator thread)."""
    for name, fn in list(vars(cls).items()):
        if callable(fn) and not name.startswith("_"):
            def make(f):
                @functools.wraps(f)
                def wrapper(self, *a, **kw):
                    with self._lock:
                        return f(self, *a, **kw)
                return wrapper
            setattr(cls, name, make(fn))
    return cls


def _redact_uri(uri: str) -> str:
    """Hide credentials in a connection URI before logging it."""
    try:
        parts = urlsplit(uri)
        if parts.password or parts.username:
            host = parts.hostname or ""
            if parts.port:
                host += f":{parts.port}"
            return urlunsplit((parts.scheme, f"***@{host}", parts.path, parts.query, parts.fragment))
    except ValueError:
        return "<unparseable URI>"
    return uri


@_synchronized
class MemoryStore:
    kind = "memory"
    # Bounds so a long-running non-persistent store does not grow without limit
    MAX_METRICS = 50_000
    MAX_AUDIT = 5_000

    def __init__(self, retention_days: int = 14):
        self._lock = threading.RLock()
        self.app_settings: dict[str, Any] = {}
        self.retention = timedelta(days=retention_days)
        self.machines: dict[str, dict] = {}
        self.metrics: list[dict] = []
        self.baselines: dict[str, dict] = {}
        self.anomalies: list[dict] = []
        self.alerts: dict[str, dict] = {}
        self.incidents: dict[str, dict] = {}
        self.audit: list[dict] = []
        self.simulator_audit: list[dict] = []

    def ping(self) -> bool:
        return True

    # ---- Machines & Metrics ----
    def create_machine(self, doc: dict) -> None:
        self.machines[doc["machine_id"]] = dict(doc)

    def get_machine(self, machine_id: str) -> Optional[dict]:
        m = self.machines.get(machine_id)
        return dict(m) if m else None

    def list_machines(self) -> list[dict]:
        return [dict(m) for m in self.machines.values()]

    def get_machine_by_token_hash(self, token_hash: str) -> Optional[dict]:
        for m in self.machines.values():
            if m.get("token_hash") == token_hash:
                return dict(m)
        return None

    def touch_machine(self, machine_id: str, when: datetime) -> None:
        self.machines[machine_id]["last_seen"] = when

    def update_machine(self, machine_id: str, patch: dict) -> Optional[dict]:
        if machine_id not in self.machines:
            return None
        self.machines[machine_id].update(patch)
        return dict(self.machines[machine_id])

    def delete_machine(self, machine_id: str) -> bool:
        if machine_id not in self.machines:
            return False
        self.machines.pop(machine_id, None)
        self.metrics = [m for m in self.metrics if m.get("machine_id") != machine_id]
        self.baselines.pop(machine_id, None)
        self.anomalies = [a for a in self.anomalies if a.get("machine_id") != machine_id]
        self.alerts = {k: v for k, v in self.alerts.items() if v.get("machine_id") != machine_id}
        self.incidents = {k: v for k, v in self.incidents.items() if v.get("machine_id") != machine_id}
        return True

    def insert_metric(self, doc: dict) -> None:
        self.metrics.append(dict(doc))
        if len(self.metrics) > self.MAX_METRICS:
            cutoff = utcnow() - self.retention
            kept = [m for m in self.metrics if m.get("timestamp") is None or m["timestamp"] >= cutoff]
            self.metrics = kept[-int(self.MAX_METRICS * 0.8):]

    def latest_metric(self, machine_id: str) -> Optional[dict]:
        rows = [m for m in self.metrics if m["machine_id"] == machine_id]
        return max(rows, key=lambda r: r["timestamp"]) if rows else None

    def metric_history(self, machine_id: str, since: datetime, limit: int) -> list[dict]:
        rows = [m for m in self.metrics if m["machine_id"] == machine_id and m["timestamp"] >= since]
        return sorted(rows, key=lambda r: r["timestamp"])[-limit:]

    def recent_metrics(self, machine_id: str, limit: int = 200) -> list[dict]:
        rows = [m for m in self.metrics if m["machine_id"] == machine_id]
        return sorted(rows, key=lambda r: r["timestamp"])[-limit:]

    # ---- Baselines & Anomalies ----
    def upsert_baseline(self, machine_id: str, doc: dict) -> None:
        self.baselines[machine_id] = {"machine_id": machine_id, **doc}

    def get_baseline(self, machine_id: str) -> Optional[dict]:
        b = self.baselines.get(machine_id)
        return dict(b) if b else None

    def insert_anomaly(self, doc: dict) -> None:
        self.anomalies.append(dict(doc))
        if len(self.anomalies) > 5000:
            self.anomalies = self.anomalies[-3000:]

    def list_anomalies(self, machine_id: Optional[str] = None, limit: int = 100) -> list[dict]:
        rows = [a for a in self.anomalies if machine_id is None or a.get("machine_id") == machine_id]
        return sorted(rows, key=lambda r: r["timestamp"], reverse=True)[:limit]

    # ---- Alerts ----
    def create_alert(self, doc: dict) -> None:
        self.alerts[doc["alert_id"]] = dict(doc)

    def get_alert(self, alert_id: str) -> Optional[dict]:
        a = self.alerts.get(alert_id)
        return dict(a) if a else None

    def update_alert(self, alert_id: str, patch: dict) -> Optional[dict]:
        if alert_id not in self.alerts:
            return None
        self.alerts[alert_id].update(patch)
        return dict(self.alerts[alert_id])

    def find_active_alert(self, machine_id: str, dedup_key: str) -> Optional[dict]:
        for a in self.alerts.values():
            if (
                a.get("machine_id") == machine_id
                and a.get("dedup_key") == dedup_key
                and a.get("status") in ("OPEN", "ACKNOWLEDGED")
            ):
                return dict(a)
        return None

    def list_alerts(
        self,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        machine_id: Optional[str] = None,
        data_source: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict]:
        rows = list(self.alerts.values())
        if status:
            rows = [r for r in rows if r.get("status") == status]
        if severity:
            rows = [r for r in rows if r.get("severity") == severity]
        if machine_id:
            rows = [r for r in rows if r.get("machine_id") == machine_id]
        if data_source:
            rows = [r for r in rows if r.get("data_source") == data_source]
        return [dict(r) for r in sorted(rows, key=lambda x: x["updated_at"], reverse=True)[:limit]]

    def count_alerts(self, status: Optional[str] = None) -> int:
        return sum(1 for a in self.alerts.values() if status is None or a.get("status") == status)

    # ---- Incident records ----
    def create_incident(self, doc: dict) -> None:
        self.incidents[doc["incident_id"]] = dict(doc)

    def get_incident(self, incident_id: str) -> Optional[dict]:
        inc = self.incidents.get(incident_id)
        return dict(inc) if inc else None

    def update_incident(self, incident_id: str, patch: dict) -> Optional[dict]:
        if incident_id not in self.incidents:
            return None
        self.incidents[incident_id].update(patch)
        return dict(self.incidents[incident_id])

    def list_incidents(self, machine_id: Optional[str] = None, limit: int = 100) -> list[dict]:
        rows = [i for i in self.incidents.values() if machine_id is None or i.get("machine_id") == machine_id]
        return [dict(r) for r in sorted(rows, key=lambda x: x["created_at"], reverse=True)[:limit]]

    def count_incidents(self, status: Optional[str] = None) -> int:
        return sum(1 for i in self.incidents.values() if status is None or i.get("status") == status)

    # ---- Persisted app settings ----
    def get_setting(self, key: str):
        return self.app_settings.get(key)

    def set_setting(self, key: str, value) -> None:
        self.app_settings[key] = value

    # ---- Audit Logs ----
    def audit_log(self, actor: str, action: str, detail: dict) -> None:
        self.audit.append({"ts": utcnow(), "actor": actor, "action": action, "detail": detail})
        if len(self.audit) > self.MAX_AUDIT:
            self.audit = self.audit[-int(self.MAX_AUDIT * 0.8):]

    def list_audit_logs(self, limit: int = 100) -> list[dict]:
        return [dict(a) for a in reversed(self.audit[-limit:])]

    def record_simulator_audit(self, entry: dict) -> dict:
        doc = {
            "audit_id": entry.get("audit_id") or new_id("saud"),
            "ts": entry.get("ts") or utcnow(),
            "incident_id": entry.get("incident_id"),
            "machine_id": entry.get("machine_id"),
            "data_source": entry.get("data_source"),
            "proposed_action": entry.get("proposed_action"),
            "decision": entry.get("decision"),
            "execution_status": entry.get("execution_status"),
            "safety_execution_mode": entry.get("safety_execution_mode"),
            "actor": entry.get("actor", "operator"),
            "reason": entry.get("reason", ""),
            "fault_cleared": bool(entry.get("fault_cleared", False)),
            "fault_mitigated": bool(entry.get("fault_mitigated", False)),
        }
        self.simulator_audit.append(doc)
        if len(self.simulator_audit) > self.MAX_AUDIT:
            self.simulator_audit = self.simulator_audit[-int(self.MAX_AUDIT * 0.8):]
        return dict(doc)

    def list_simulator_audit(self, limit: int = 100, incident_id: Optional[str] = None) -> list[dict]:
        rows = [
            r for r in self.simulator_audit
            if incident_id is None or r.get("incident_id") == incident_id
        ]
        return [dict(r) for r in reversed(rows[-limit:])]


class MongoStore:
    kind = "mongo"

    def __init__(self, uri: str, db_name: str, retention_days: int):
        from pymongo import MongoClient, ASCENDING, DESCENDING
        self.client = MongoClient(uri, serverSelectionTimeoutMS=3000, tz_aware=True)
        self.db = self.client[db_name]
        self.db.machines.create_index([("machine_id", ASCENDING)], unique=True)
        self.db.machines.create_index([("token_hash", ASCENDING)])
        self.db.machine_metrics.create_index([("machine_id", ASCENDING), ("timestamp", DESCENDING)])
        # Retention policy: MongoDB deletes raw metrics automatically.
        self._ensure_ttl_index("machine_metrics", retention_days * 86400)
        self.db.baselines.create_index([("machine_id", ASCENDING)], unique=True)
        self.db.anomalies.create_index([("machine_id", ASCENDING), ("timestamp", DESCENDING)])
        self._ensure_ttl_index("anomalies", retention_days * 86400)
        self.db.alerts.create_index([("alert_id", ASCENDING)], unique=True)
        self.db.alerts.create_index([("machine_id", ASCENDING), ("status", ASCENDING)])
        self.db.incidents.create_index([("incident_id", ASCENDING)], unique=True)
        self.db.incidents.create_index([("created_at", DESCENDING)])
        self.db.audit_logs.create_index([("ts", DESCENDING)])
        self.db.simulator_audit.create_index([("ts", DESCENDING)])
        self.db.simulator_audit.create_index([("incident_id", ASCENDING)])

    def _ensure_ttl_index(self, collection: str, seconds: int) -> None:
        """Create the TTL index, or update its expiry if METRICS_RETENTION_DAYS changed."""
        from pymongo import ASCENDING
        from pymongo.errors import OperationFailure
        try:
            self.db[collection].create_index([("timestamp", ASCENDING)], expireAfterSeconds=seconds)
        except OperationFailure as exc:
            if exc.code not in (85, 86):  # IndexOptionsConflict / IndexKeySpecsConflict
                raise
            self.db.command({
                "collMod": collection,
                "index": {"keyPattern": {"timestamp": 1}, "expireAfterSeconds": seconds},
            })

    def ping(self) -> bool:
        try:
            self.client.admin.command("ping")
            return True
        except Exception:
            return False

    def create_machine(self, doc):
        self.db.machines.insert_one(dict(doc))

    def get_machine(self, machine_id):
        return self.db.machines.find_one({"machine_id": machine_id}, {"_id": 0})

    def list_machines(self):
        return list(self.db.machines.find({}, {"_id": 0}))

    def get_machine_by_token_hash(self, token_hash: str) -> Optional[dict]:
        return self.db.machines.find_one({"token_hash": token_hash}, {"_id": 0})

    def touch_machine(self, machine_id, when):
        self.db.machines.update_one({"machine_id": machine_id}, {"$set": {"last_seen": when}})

    def update_machine(self, machine_id: str, patch: dict) -> Optional[dict]:
        self.db.machines.update_one({"machine_id": machine_id}, {"$set": patch})
        return self.get_machine(machine_id)

    def delete_machine(self, machine_id: str) -> bool:
        res = self.db.machines.delete_one({"machine_id": machine_id})
        if res.deleted_count == 0:
            return False
        self.db.machine_metrics.delete_many({"machine_id": machine_id})
        self.db.baselines.delete_one({"machine_id": machine_id})
        self.db.anomalies.delete_many({"machine_id": machine_id})
        self.db.alerts.delete_many({"machine_id": machine_id})
        self.db.incidents.delete_many({"machine_id": machine_id})
        return True

    def insert_metric(self, doc):
        self.db.machine_metrics.insert_one(dict(doc))

    def latest_metric(self, machine_id):
        return self.db.machine_metrics.find_one(
            {"machine_id": machine_id}, {"_id": 0}, sort=[("timestamp", -1)])

    def metric_history(self, machine_id, since, limit):
        cur = self.db.machine_metrics.find(
            {"machine_id": machine_id, "timestamp": {"$gte": since}}, {"_id": 0}
        ).sort("timestamp", -1).limit(limit)
        return list(reversed(list(cur)))

    def recent_metrics(self, machine_id: str, limit: int = 200) -> list[dict]:
        cur = self.db.machine_metrics.find(
            {"machine_id": machine_id}, {"_id": 0}
        ).sort("timestamp", -1).limit(limit)
        return list(reversed(list(cur)))

    def upsert_baseline(self, machine_id: str, doc: dict) -> None:
        self.db.baselines.update_one(
            {"machine_id": machine_id},
            {"$set": {"machine_id": machine_id, **doc}},
            upsert=True,
        )

    def get_baseline(self, machine_id: str) -> Optional[dict]:
        return self.db.baselines.find_one({"machine_id": machine_id}, {"_id": 0})

    def insert_anomaly(self, doc: dict) -> None:
        self.db.anomalies.insert_one(dict(doc))

    def list_anomalies(self, machine_id: Optional[str] = None, limit: int = 100) -> list[dict]:
        q: dict[str, Any] = {}
        if machine_id:
            q["machine_id"] = machine_id
        return list(self.db.anomalies.find(q, {"_id": 0}).sort("timestamp", -1).limit(limit))

    def create_alert(self, doc: dict) -> None:
        self.db.alerts.insert_one(dict(doc))

    def get_alert(self, alert_id: str) -> Optional[dict]:
        return self.db.alerts.find_one({"alert_id": alert_id}, {"_id": 0})

    def update_alert(self, alert_id: str, patch: dict) -> Optional[dict]:
        self.db.alerts.update_one({"alert_id": alert_id}, {"$set": patch})
        return self.get_alert(alert_id)

    def find_active_alert(self, machine_id: str, dedup_key: str) -> Optional[dict]:
        return self.db.alerts.find_one(
            {"machine_id": machine_id, "dedup_key": dedup_key, "status": {"$in": ["OPEN", "ACKNOWLEDGED"]}},
            {"_id": 0},
        )

    def list_alerts(
        self,
        status: Optional[str] = None,
        severity: Optional[str] = None,
        machine_id: Optional[str] = None,
        data_source: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict]:
        q: dict[str, Any] = {}
        if status:
            q["status"] = status
        if severity:
            q["severity"] = severity
        if machine_id:
            q["machine_id"] = machine_id
        if data_source:
            q["data_source"] = data_source
        return list(self.db.alerts.find(q, {"_id": 0}).sort("updated_at", -1).limit(limit))

    def count_alerts(self, status: Optional[str] = None) -> int:
        return self.db.alerts.count_documents({"status": status} if status else {})

    def create_incident(self, doc: dict) -> None:
        self.db.incidents.insert_one(dict(doc))

    def get_incident(self, incident_id: str) -> Optional[dict]:
        return self.db.incidents.find_one({"incident_id": incident_id}, {"_id": 0})

    def update_incident(self, incident_id: str, patch: dict) -> Optional[dict]:
        self.db.incidents.update_one({"incident_id": incident_id}, {"$set": patch})
        return self.get_incident(incident_id)

    def list_incidents(self, machine_id: Optional[str] = None, limit: int = 100) -> list[dict]:
        q: dict[str, Any] = {}
        if machine_id:
            q["machine_id"] = machine_id
        return list(self.db.incidents.find(q, {"_id": 0}).sort("created_at", -1).limit(limit))

    def count_incidents(self, status: Optional[str] = None) -> int:
        return self.db.incidents.count_documents({"status": status} if status else {})

    def get_setting(self, key: str):
        doc = self.db.app_settings.find_one({"_id": key})
        return doc.get("value") if doc else None

    def set_setting(self, key: str, value) -> None:
        self.db.app_settings.update_one({"_id": key}, {"$set": {"value": value}}, upsert=True)

    def audit_log(self, actor, action, detail):
        self.db.audit_logs.insert_one(
            {"ts": utcnow(), "actor": actor, "action": action, "detail": detail})

    def list_audit_logs(self, limit: int = 100) -> list[dict]:
        return list(self.db.audit_logs.find({}, {"_id": 0}).sort("ts", -1).limit(limit))

    def record_simulator_audit(self, entry: dict) -> dict:
        doc = {
            "audit_id": entry.get("audit_id") or new_id("saud"),
            "ts": entry.get("ts") or utcnow(),
            "incident_id": entry.get("incident_id"),
            "machine_id": entry.get("machine_id"),
            "data_source": entry.get("data_source"),
            "proposed_action": entry.get("proposed_action"),
            "decision": entry.get("decision"),
            "execution_status": entry.get("execution_status"),
            "safety_execution_mode": entry.get("safety_execution_mode"),
            "actor": entry.get("actor", "operator"),
            "reason": entry.get("reason", ""),
            "fault_cleared": bool(entry.get("fault_cleared", False)),
            "fault_mitigated": bool(entry.get("fault_mitigated", False)),
        }
        self.db.simulator_audit.insert_one(dict(doc))
        return doc

    def list_simulator_audit(self, limit: int = 100, incident_id: Optional[str] = None) -> list[dict]:
        q: dict[str, Any] = {}
        if incident_id is not None:
            q["incident_id"] = incident_id
        return list(self.db.simulator_audit.find(q, {"_id": 0}).sort("ts", -1).limit(limit))


def build_store(settings):
    if settings.storage_backend == "memory":
        return MemoryStore(settings.metrics_retention_days)
    try:
        store = MongoStore(settings.mongodb_uri, settings.mongodb_db, settings.metrics_retention_days)
        if not store.ping():
            raise RuntimeError("ping failed")
        return store
    except Exception as exc:
        if settings.app_env == "development" and getattr(settings, "memory_fallback", False):
            import warnings
            warnings.warn(
                f"MongoDB unreachable at {_redact_uri(settings.mongodb_uri)} ({type(exc).__name__}); "
                "falling back to the NON-PERSISTENT in-memory store. Set MEMORY_FALLBACK=false to disable.",
                RuntimeWarning,
                stacklevel=2,
            )
            return MemoryStore(settings.metrics_retention_days)
        raise RuntimeError(
            "MongoDB unreachable at the configured MONGODB_URI. Start MongoDB or set "
            "STORAGE_BACKEND=memory for a non-persistent run.") from exc
