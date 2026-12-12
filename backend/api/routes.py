"""REST and WebSocket API routes for OpsGenie-Lite (Phases 1-8)."""
from dataclasses import replace
from datetime import timedelta
from typing import Literal, Optional

from pydantic import BaseModel
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect

from ..database.store import new_machine_id, utcnow
from ..ml.baseline import compute_machine_baseline
from ..ml.evaluation import run_honest_evaluation
from ..ml.predictor import forecast_metrics
from ..schemas.models import (
    FaultInjectRequest,
    HealthReport,
    IncidentAnalyzeRequest,
    MachineRegister,
    MachineRegistered,
    MachineThresholdsConfig,
    MetricSample,
    OperatingModeRequest,
    RemediationApproveRequest,
    SimulatorRemediateRequest,
    SimulatorStartRequest,
    SimulatorStepRequest,
)
from ..security.auth import constant_time_equal, hash_token, new_agent_token
from ..security.safety import ACTION_CATALOG
from ..services.alert_triage import group_alerts
from ..services.health import evaluate_health, resolve_machine_thresholds
from ..services.ingestion import process_metric_sample
from ..services.research import analyze_research_insights
from ..workflows.incident_graph import run_incident_investigation

router = APIRouter(prefix="/api/v1")
ws_router = APIRouter()


def _ctx(request: Request):
    st = request.app.state
    return st.store, st.settings, st.limiter


def _client_ip(conn) -> str:
    return conn.client.host if conn.client else "unknown"


def _check_key(app_state, client_ip: str, supplied: str, expected: str) -> bool:
    """Constant-time key check with a per-IP budget for failed attempts (brute-force guard)."""
    limiter = app_state.auth_fail_limiter
    if limiter.is_blocked(client_ip):
        raise HTTPException(429, "Too many failed authentication attempts; try again later")
    if constant_time_equal(supplied, expected):
        return True
    limiter.allow(client_ip)  # record the failure
    return False


def require_dashboard(request: Request, x_api_key: str = Header(default="")):
    st = request.app.state
    if not _check_key(st, _client_ip(request), x_api_key, st.settings.dashboard_api_key):
        raise HTTPException(401, "Invalid or missing X-API-Key")


def require_agent(request: Request, authorization: str = Header(default="")):
    store, _, limiter = _ctx(request)
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "Missing agent bearer token")
    machine = store.get_machine_by_token_hash(hash_token(token))
    if machine is None:
        raise HTTPException(401, "Invalid agent token")
    if not limiter.allow(machine["machine_id"]):
        raise HTTPException(429, "Rate limit exceeded")
    return machine


# ---- Status & Enrollment ----
@router.get("/status", dependencies=[Depends(require_dashboard)])
def status(request: Request):
    st = request.app.state
    open_alerts = st.store.count_alerts(status="OPEN")
    open_incidents = st.store.count_incidents(status="OPEN")
    return {
        "service": "OpsGenie-Lite",
        "storage": st.store.kind,
        "storage_ok": st.store.ping(),
        "operating_mode": st.settings.operating_mode,
        "real_remediation_enabled": False,
        "open_alerts": open_alerts,
        "open_incidents": open_incidents,
        "simulator_running": st.simulator.running,
        "ws_clients": st.live_hub.client_count,
    }


@router.post("/machines/register", response_model=MachineRegistered)
def register(
    body: MachineRegister,
    request: Request,
    x_enrollment_key: str = Header(default=""),
):
    store, settings, _ = _ctx(request)
    if not _check_key(request.app.state, _client_ip(request), x_enrollment_key, settings.agent_enrollment_key):
        raise HTTPException(401, "Invalid enrollment key")
    if body.host_machine_id and not store.get_machine(body.host_machine_id):
        raise HTTPException(422, "host_machine_id does not match a registered machine")
    token = new_agent_token()
    if body.machine_id:
        existing = store.get_machine(body.machine_id)
        if existing:
            # Re-registration of a known agent (e.g. its token was lost/rejected): keep the same
            # machine and its history, rotate the token. Only the same host may reclaim an id.
            if existing.get("hostname") != body.hostname or existing.get("data_source") != body.data_source:
                raise HTTPException(409, "machine_id belongs to a different host")
            store.update_machine(body.machine_id, {
                "os_name": body.os_name,
                "platform": body.platform,
                "token_hash": hash_token(token),
            })
            store.audit_log("agent-enrollment", "machine_reregistered",
                            {"machine_id": body.machine_id, "hostname": body.hostname})
            return MachineRegistered(machine_id=body.machine_id, agent_token=token)
    # Reuse the agent's previous id when the record is gone (e.g. in-memory backend restarted)
    mid = body.machine_id if body.machine_id and not store.get_machine(body.machine_id) else new_machine_id()
    store.create_machine(
        {
            "machine_id": mid,
            "hostname": body.hostname,
            "os_name": body.os_name,
            "platform": body.platform,
            "data_source": body.data_source,
            "host_machine_id": body.host_machine_id,
            "rack": body.rack,
            "depends_on": body.depends_on,
            "thresholds": body.thresholds.model_dump(exclude_none=True) if body.thresholds else None,
            "token_hash": hash_token(token),
            "registered_at": utcnow(),
            "last_seen": None,
        }
    )
    store.audit_log("agent-enrollment", "machine_registered", {"machine_id": mid, "hostname": body.hostname})
    return MachineRegistered(machine_id=mid, agent_token=token)


@router.post("/metrics", status_code=202)
def ingest(sample: MetricSample, request: Request, machine=Depends(require_agent)):
    st = request.app.state
    res = process_metric_sample(
        st.store,
        st.detector,
        st.alert_service,
        machine,
        sample.model_dump(),
        live_hub=st.live_hub,
    )
    return {
        "accepted": True,
        "is_anomaly": res["anomaly"]["is_anomaly"],
        "anomaly_score": res["anomaly"]["anomaly_score"],
    }


# ---- Machine Health, History, Baselines, Anomalies, Forecasts, Research ----
def _health(store, settings, m) -> HealthReport:
    latest = store.latest_metric(m["machine_id"])
    last_seen = m.get("last_seen")
    st, score, reasons = evaluate_health(latest, last_seen, settings.agent_stale_seconds, machine=m)
    temp = "Sensor unavailable"
    if latest and latest.get("temperature_c") is not None:
        temp = f"{latest['temperature_c']:.1f} C"
    return HealthReport(
        machine_id=m["machine_id"],
        hostname=m["hostname"],
        platform=m["platform"],
        data_source=m["data_source"],
        status=st,
        score=score,
        reasons=reasons,
        last_seen=last_seen,
        latest=latest,
        temperature=temp,
        shares_resources_with=m.get("host_machine_id"),
        thresholds=_effective_thresholds(m),
    )


def _effective_thresholds(m) -> dict:
    """Warn/crit levels actually applied to this machine (defaults merged with its overrides)."""
    eff = resolve_machine_thresholds(m)
    out = {k: {"warn": w, "crit": c} for k, (w, c, _clear) in eff["metrics"].items()}
    out.update({k: {"warn": w, "crit": c} for k, (w, c, _clear, _l, _u) in eff["sensors"].items()})
    return out


@router.get("/machines", response_model=list[HealthReport], dependencies=[Depends(require_dashboard)])
def machines(request: Request, data_source: Optional[str] = Query(default=None)):
    store, settings, _ = _ctx(request)
    items = store.list_machines()
    if data_source in ("REAL", "SIMULATED"):
        items = [m for m in items if m.get("data_source") == data_source]
    return [_health(store, settings, m) for m in items]


@router.get("/machines/{machine_id}/health", response_model=HealthReport, dependencies=[Depends(require_dashboard)])
def machine_health(machine_id: str, request: Request):
    store, settings, _ = _ctx(request)
    m = store.get_machine(machine_id)
    if not m:
        raise HTTPException(404, "Unknown machine")
    return _health(store, settings, m)


@router.post("/machines/{machine_id}/thresholds", dependencies=[Depends(require_dashboard)])
def update_machine_thresholds(machine_id: str, body: MachineThresholdsConfig, request: Request):
    store, _, _ = _ctx(request)
    m = store.get_machine(machine_id)
    if not m:
        raise HTTPException(404, "Unknown machine")
    thresholds = body.model_dump(exclude_none=True)
    updated = store.update_machine(machine_id, {"thresholds": thresholds})
    store.audit_log("operator", "machine_thresholds_updated", {"machine_id": machine_id, "thresholds": thresholds})
    return {"machine_id": machine_id, "thresholds": (updated or {}).get("thresholds")}


@router.delete("/machines/{machine_id}", dependencies=[Depends(require_dashboard)])
def delete_machine(machine_id: str, request: Request):
    st = request.app.state
    m = st.store.get_machine(machine_id)
    if not m:
        raise HTTPException(404, "Unknown machine")
    st.simulator.clear_fault(machine_id)
    st.store.delete_machine(machine_id)
    st.store.audit_log("operator", "machine_removed", {"machine_id": machine_id, "hostname": m.get("hostname")})
    st.live_hub.broadcast_sync("metric", {"machine_id": machine_id, "deleted": True})
    return {"deleted": True, "machine_id": machine_id}


@router.get("/machines/{machine_id}/metrics", dependencies=[Depends(require_dashboard)])
def history(
    machine_id: str,
    request: Request,
    minutes: int = Query(60, ge=1, le=10080),
    limit: int = Query(500, ge=1, le=5000),
):
    store, _, _ = _ctx(request)
    if not store.get_machine(machine_id):
        raise HTTPException(404, "Unknown machine")
    rows = store.metric_history(machine_id, utcnow() - timedelta(minutes=minutes), limit)
    return {"machine_id": machine_id, "count": len(rows), "metrics": rows}


@router.get("/machines/{machine_id}/baseline", dependencies=[Depends(require_dashboard)])
def machine_baseline(machine_id: str, request: Request):
    store, settings, _ = _ctx(request)
    if not store.get_machine(machine_id):
        raise HTTPException(404, "Unknown machine")
    cached = store.get_baseline(machine_id)
    if cached:
        return cached
    hist = store.recent_metrics(machine_id, limit=200)
    return {"machine_id": machine_id, **compute_machine_baseline(hist, settings.baseline_min_samples)}


@router.get("/machines/{machine_id}/anomalies", dependencies=[Depends(require_dashboard)])
def machine_anomalies(
    machine_id: str,
    request: Request,
    limit: int = Query(50, ge=1, le=500),
):
    store, _, _ = _ctx(request)
    if not store.get_machine(machine_id):
        raise HTTPException(404, "Unknown machine")
    rows = store.list_anomalies(machine_id=machine_id, limit=limit)
    return {"machine_id": machine_id, "count": len(rows), "anomalies": rows}


@router.get("/machines/{machine_id}/forecast", dependencies=[Depends(require_dashboard)])
def machine_forecast(machine_id: str, request: Request):
    store, _, _ = _ctx(request)
    m = store.get_machine(machine_id)
    if not m:
        raise HTTPException(404, "Unknown machine")
    hist = store.recent_metrics(machine_id, limit=120)
    return {"machine_id": machine_id, "data_source": m["data_source"], **forecast_metrics(hist)}


@router.get("/machines/{machine_id}/research", dependencies=[Depends(require_dashboard)])
def machine_research(machine_id: str, request: Request):
    store, settings, _ = _ctx(request)
    m = store.get_machine(machine_id)
    if not m:
        raise HTTPException(404, "Unknown machine")
    hist = store.recent_metrics(machine_id, limit=200)
    return {
        "data_source": m["data_source"],
        **analyze_research_insights(machine_id, hist, settings.baseline_min_samples),
    }


# ---- Alerts ----
@router.get("/alerts", dependencies=[Depends(require_dashboard)])
def list_alerts(
    request: Request,
    status: Optional[str] = Query(default=None),
    severity: Optional[str] = Query(default=None),
    machine_id: Optional[str] = Query(default=None),
    data_source: Optional[str] = Query(default=None),
    limit: int = Query(200, ge=1, le=500),
):
    store, _, _ = _ctx(request)
    rows = store.list_alerts(
        status=status, severity=severity, machine_id=machine_id, data_source=data_source, limit=limit
    )
    return {"count": len(rows), "alerts": rows}


@router.get("/alerts/grouped", dependencies=[Depends(require_dashboard)])
def grouped_alerts(request: Request):
    """Alert-fatigue view: raw alerts collapsed into probable-cause clusters."""
    return group_alerts(request.app.state.store)


@router.post("/alerts/{alert_id}/acknowledge", dependencies=[Depends(require_dashboard)])
def ack_alert(alert_id: str, request: Request):
    st = request.app.state
    updated = st.alert_service.acknowledge(st.store, alert_id)
    if not updated:
        raise HTTPException(404, "Unknown alert")
    st.live_hub.broadcast_sync("alert", updated)
    return updated


@router.post("/alerts/{alert_id}/resolve", dependencies=[Depends(require_dashboard)])
def resolve_alert(alert_id: str, request: Request):
    st = request.app.state
    updated = st.alert_service.resolve(st.store, alert_id)
    if not updated:
        raise HTTPException(404, "Unknown alert")
    st.live_hub.broadcast_sync("alert", updated)
    return updated


class AlertReopenRequest(BaseModel):
    status: Literal["OPEN", "ACKNOWLEDGED"] = "OPEN"


@router.post("/alerts/{alert_id}/reopen", dependencies=[Depends(require_dashboard)])
def reopen_alert(alert_id: str, body: AlertReopenRequest, request: Request):
    """Undo for a manual resolve."""
    st = request.app.state
    updated = st.alert_service.reopen(st.store, alert_id, body.status)
    if not updated:
        raise HTTPException(404, "Unknown alert")
    st.live_hub.broadcast_sync("alert", updated)
    return updated


@router.post("/alerts/resolve-all", dependencies=[Depends(require_dashboard)])
def resolve_all_alerts(
    request: Request,
    machine_id: Optional[str] = Query(default=None),
    data_source: Optional[str] = Query(default=None),
):
    st = request.app.state
    resolved_count = 0
    for status in ("OPEN", "ACKNOWLEDGED"):
        while True:  # page until no active alerts remain (no silent 500-row cap)
            rows = st.store.list_alerts(status=status, machine_id=machine_id, data_source=data_source, limit=500)
            progressed = False
            for row in rows:
                if st.alert_service.resolve(st.store, row["alert_id"]):
                    resolved_count += 1
                    progressed = True
            if len(rows) < 500 or not progressed:
                break
    if resolved_count:
        st.live_hub.broadcast_sync("alert", {"bulk_resolved": resolved_count})
    return {"resolved_count": resolved_count}


# ---- Incident Investigation ----
@router.post("/incidents/analyze", dependencies=[Depends(require_dashboard)])
def analyze_incident(body: IncidentAnalyzeRequest, request: Request):
    st = request.app.state
    if not st.store.get_machine(body.machine_id):
        raise HTTPException(404, "Unknown machine")
    incident = run_incident_investigation(
        st.store,
        st.settings,
        st.detector,
        st.safety,
        machine_id=body.machine_id,
        trigger_alert_id=body.alert_id,
        human_approved=False,
        # Real progress, streamed to the dashboard as each step actually happens
        progress=lambda ev: st.live_hub.broadcast_sync(
            "investigation_progress", {"machine_id": body.machine_id, **ev}),
    )
    st.live_hub.broadcast_sync("incident", incident)
    return incident


@router.get("/incidents", dependencies=[Depends(require_dashboard)])
def list_incidents(
    request: Request,
    machine_id: Optional[str] = Query(default=None),
    limit: int = Query(100, ge=1, le=500),
):
    store, _, _ = _ctx(request)
    rows = store.list_incidents(machine_id=machine_id, limit=limit)
    return {"count": len(rows), "incidents": rows}


@router.get("/incidents/{incident_id}", dependencies=[Depends(require_dashboard)])
def get_incident(incident_id: str, request: Request):
    store, _, _ = _ctx(request)
    inc = store.get_incident(incident_id)
    if not inc:
        raise HTTPException(404, "Unknown incident")
    return inc


@router.post("/incidents/{incident_id}/approve-remediation", dependencies=[Depends(require_dashboard)])
def approve_remediation(incident_id: str, body: RemediationApproveRequest, request: Request):
    st = request.app.state
    inc = st.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(404, "Unknown incident")
    action_id = body.action_id or inc.get("remediation_plan", {}).get("recommended_action", "inspect_only")
    try:
        res = st.simulator.apply_remediation(
            inc["machine_id"],
            action_id,
            st.settings,
            st.store,
            st.safety,
            human_approved=body.approved,
            actor=body.approved_by,
            incident_id=incident_id,
            execution_target=body.execution_target,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    new_plan = dict(inc.get("remediation_plan", {}))
    new_plan["safety_decision"] = res["safety_decision"]
    new_plan["executed"] = res["executed"]
    if body.approved and res["executed"]:
        new_plan["approved_by"] = body.approved_by
    elif not body.approved:
        new_plan["rejected_by"] = body.approved_by
    execution_history = list(new_plan.get("execution_history") or [])
    execution_history.append(
        {
            "action_id": action_id,
            "approved_by": body.approved_by,
            "executed": bool(res.get("executed")),
            "effective": bool(res.get("effective", False)),
            "outcome": res.get("message") or res["safety_decision"]["reason"],
            "recorded_at": utcnow(),
        }
    )
    new_plan["execution_history"] = execution_history
    if res["executed"]:
        done_actions = list(new_plan.get("executed_actions") or [])
        if action_id not in done_actions:
            done_actions.append(action_id)
        new_plan["executed_actions"] = done_actions
    # Only an action that actually changed the fault counts as mitigation (notifications/inspections do not)
    effective = res.get("effective", res["executed"])
    updated = st.store.update_incident(
        incident_id,
        {
            "remediation_plan": new_plan,
            "status": "MITIGATED" if (res["executed"] and effective) else inc["status"],
            "updated_at": utcnow(),
        },
    )
    if res.get("executed") and effective and inc.get("data_source") == "SIMULATED":
        st.simulator.step(st.store, st.detector, st.alert_service, live_hub=st.live_hub, steps=2)
    st.live_hub.broadcast_sync("incident", updated)
    return {"incident": updated, "execution": res}


@router.post("/incidents/{incident_id}/resolve", dependencies=[Depends(require_dashboard)])
def resolve_incident(incident_id: str, request: Request):
    st = request.app.state
    inc = st.store.get_incident(incident_id)
    if not inc:
        raise HTTPException(404, "Unknown incident")
    now = utcnow()
    updated = st.store.update_incident(
        incident_id,
        {"status": "RESOLVED", "resolved_at": now, "updated_at": now},
    )
    st.store.audit_log("operator", "incident_resolved", {"incident_id": incident_id, "machine_id": inc["machine_id"]})
    st.live_hub.broadcast_sync("incident", updated)
    return updated


# ---- Phase 5: Honest Evaluation on Labelled Synthetic Benchmark ----
@router.get("/ml/evaluation", dependencies=[Depends(require_dashboard)])
def ml_evaluation(request: Request, refresh: bool = Query(default=False)):
    st = request.app.state
    if refresh or st.cached_evaluation is None:
        st.cached_evaluation = run_honest_evaluation(seed=42)
    return st.cached_evaluation


# ---- Phase 7: Data-Center Simulator & Safety Engine ----
@router.get("/simulator/status", dependencies=[Depends(require_dashboard)])
def simulator_status(request: Request):
    st = request.app.state
    return {
        **st.simulator.status(),
        "operating_mode": st.settings.operating_mode,
        "real_remediation_enabled": False,
        "action_catalog": ACTION_CATALOG,
        "baseline_min_samples": st.settings.baseline_min_samples,
    }


@router.post("/simulator/start", dependencies=[Depends(require_dashboard)])
async def simulator_start(body: SimulatorStartRequest, request: Request):
    # async on purpose: start() must run on the event loop to create the tick task
    st = request.app.state
    st.simulator.start(st, interval_seconds=body.interval_seconds)
    st.store.audit_log("operator", "simulator_started", {"interval_seconds": body.interval_seconds})
    return st.simulator.status()


@router.post("/simulator/stop", dependencies=[Depends(require_dashboard)])
def simulator_stop(request: Request):
    st = request.app.state
    st.simulator.stop()
    st.store.audit_log("operator", "simulator_stopped", {})
    return st.simulator.status()


@router.post("/simulator/step", dependencies=[Depends(require_dashboard)])
def simulator_step(body: SimulatorStepRequest, request: Request):
    st = request.app.state
    return st.simulator.step(
        st.store, st.detector, st.alert_service, live_hub=st.live_hub, steps=body.steps
    )


@router.post("/simulator/inject", dependencies=[Depends(require_dashboard)])
def simulator_inject(body: FaultInjectRequest, request: Request):
    st = request.app.state
    st.simulator.ensure_nodes_registered(st.store)
    try:
        res = st.simulator.inject_fault(body.machine_id, body.fault_type, body.intensity)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    st.store.audit_log("operator", "simulator_fault_injected", res)
    st.live_hub.broadcast_sync("simulator", st.simulator.status())
    return res


@router.post("/simulator/reset", dependencies=[Depends(require_dashboard)])
def simulator_reset(request: Request):
    st = request.app.state
    st.simulator.reset()
    st.store.audit_log("operator", "simulator_reset", {})
    if st.simulator.tick_count > 0:
        st.simulator.step(st.store, st.detector, st.alert_service, live_hub=st.live_hub, steps=2)
    st.live_hub.broadcast_sync("simulator", st.simulator.status())
    return st.simulator.status()


@router.post("/simulator/mode", dependencies=[Depends(require_dashboard)])
def simulator_mode(body: OperatingModeRequest, request: Request):
    """Switch simulator mode; real-machine actions remain blocked in every mode."""
    st = request.app.state
    st.settings = replace(st.settings, operating_mode=body.mode)
    st.store.set_setting("operating_mode", body.mode)  # survives backend restarts
    st.store.audit_log("operator", "operating_mode_changed", {"operating_mode": body.mode})
    st.live_hub.broadcast_sync("simulator", st.simulator.status())
    return {
        "operating_mode": st.settings.operating_mode,
        "real_remediation_enabled": False,
    }


@router.post("/simulator/remediate", dependencies=[Depends(require_dashboard)])
def simulator_remediate(body: SimulatorRemediateRequest, request: Request):
    st = request.app.state
    try:
        res = st.simulator.apply_remediation(
            body.machine_id,
            body.action_id,
            st.settings,
            st.store,
            st.safety,
            human_approved=body.human_approved,
            incident_id=body.incident_id,
            execution_target=body.execution_target,
        )
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    if res.get("executed") and res.get("effective"):
        m = st.store.get_machine(body.machine_id)
        if m and m.get("data_source") == "SIMULATED":
            st.simulator.step(st.store, st.detector, st.alert_service, live_hub=st.live_hub, steps=2)
    st.live_hub.broadcast_sync("simulator", st.simulator.status())
    return res


@router.get("/simulator/audit", dependencies=[Depends(require_dashboard)])
def simulator_audit_logs(
    request: Request,
    incident_id: Optional[str] = Query(default=None),
    limit: int = Query(100, ge=1, le=500),
):
    store, _, _ = _ctx(request)
    rows = store.list_simulator_audit(limit=limit, incident_id=incident_id)
    return {"count": len(rows), "logs": rows}


@router.get("/audit", dependencies=[Depends(require_dashboard)])
def audit_logs(request: Request, limit: int = Query(100, ge=1, le=500)):
    store, _, _ = _ctx(request)
    return {"logs": store.list_audit_logs(limit=limit)}


# ---- Phase 8: Live WebSocket Stream ----
@ws_router.websocket("/ws/live")
async def ws_live(websocket: WebSocket, api_key: str = Query(default="")):
    st = websocket.app.state
    try:
        authorized = _check_key(st, _client_ip(websocket), api_key, st.settings.dashboard_api_key)
    except HTTPException:
        authorized = False
    if not authorized:
        await websocket.close(code=1008, reason="Unauthorized")
        return
    await st.live_hub.connect(websocket)
    try:
        await websocket.send_json(
            {
                "type": "connected",
                "payload": {
                    "operating_mode": st.settings.operating_mode,
                    "simulator_running": st.simulator.running,
                },
            }
        )
        while True:
            # Keep connection open; ignore ping/keepalive text
            await websocket.receive_text()
    except WebSocketDisconnect:
        st.live_hub.disconnect(websocket)
    except Exception:
        st.live_hub.disconnect(websocket)
