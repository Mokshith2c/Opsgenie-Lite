import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.database.store import MemoryStore
from backend.main import create_app

S = Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash-key", "enroll-key", "simulate", False, 14, 45, 120)
HDR = {"X-API-Key": "dash-key"}


@pytest.fixture()
def client():
    return TestClient(create_app(S, MemoryStore()))


def test_websocket_auth_and_e2e_flow(client):
    # Unauthenticated WS rejected
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/live?api_key=wrong"):
            pass

    # Authenticated WS connects and receives welcome frame
    with client.websocket_connect("/ws/live?api_key=dash-key") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "connected"
        assert hello["payload"]["operating_mode"] == "simulate"

    # Step simulator, inject fault, verify alerts + incident + evaluation APIs
    assert client.post("/api/v1/simulator/step", json={"steps": 22}, headers=HDR).status_code == 200
    assert client.post(
        "/api/v1/simulator/inject",
        json={"machine_id": "sim-db-01", "fault_type": "cpu_saturation", "intensity": 1.2},
        headers=HDR,
    ).status_code == 200
    assert client.post("/api/v1/simulator/step", json={"steps": 2}, headers=HDR).status_code == 200

    alerts = client.get("/api/v1/alerts?status=OPEN&data_source=SIMULATED", headers=HDR).json()
    assert alerts["count"] >= 1

    inc = client.post("/api/v1/incidents/analyze", json={"machine_id": "sim-db-01"}, headers=HDR).json()
    assert inc["analysis_method"] == "deterministic_fallback"
    assert inc["related_alerts"]

    ev = client.get("/api/v1/ml/evaluation", headers=HDR).json()
    assert ev["anomaly_detection"]["f1"] > 0.5

    fc = client.get("/api/v1/machines/sim-db-01/forecast", headers=HDR).json()
    assert fc["ready"] is True

    res = client.get("/api/v1/machines/sim-db-01/research", headers=HDR).json()
    assert "drift" in res


def test_rest_actions_are_broadcast_to_websocket_clients(client):
    """Sync endpoints run in worker threads; their broadcasts must still reach clients."""
    import queue
    import threading
    with client.websocket_connect("/ws/live?api_key=dash-key") as ws:
        ws.receive_json()  # "connected"
        r = client.post("/api/v1/simulator/inject",
                        json={"machine_id": "sim-db-01", "fault_type": "cpu_saturation", "intensity": 1.0},
                        headers={"X-API-Key": "dash-key"})
        assert r.status_code == 200
        q = queue.Queue()
        threading.Thread(target=lambda: q.put(ws.receive_json()), daemon=True).start()
        assert q.get(timeout=5)["type"] == "simulator"


def _register(client, **extra):
    body = {"hostname": "box-1", "os_name": "Ubuntu", "platform": "linux", **extra}
    return client.post("/api/v1/machines/register", json=body, headers={"X-Enrollment-Key": S.agent_enrollment_key})


def test_reregistration_reclaims_same_machine_id_and_rotates_token(client):
    first = _register(client).json()
    again = _register(client, machine_id=first["machine_id"])
    assert again.status_code == 200
    assert again.json()["machine_id"] == first["machine_id"]
    assert again.json()["agent_token"] != first["agent_token"]
    machines = client.get("/api/v1/machines", headers={"X-API-Key": "dash-key"}).json()
    assert sum(1 for m in machines if m["hostname"] == "box-1") == 1
    # the old token no longer works
    r = client.post("/api/v1/metrics", json={}, headers={"Authorization": f"Bearer {first['agent_token']}"})
    assert r.status_code == 401
    # a different host cannot take over the id
    other = client.post("/api/v1/machines/register",
                        json={"hostname": "evil", "os_name": "x", "platform": "linux", "machine_id": first["machine_id"]},
                        headers={"X-Enrollment-Key": S.agent_enrollment_key})
    assert other.status_code == 409


def test_health_report_exposes_effective_thresholds(client):
    _register(client, thresholds={"cpu_percent": {"warn": 60, "crit": 70}})
    m = next(m for m in client.get("/api/v1/machines", headers={"X-API-Key": "dash-key"}).json() if m["hostname"] == "box-1")
    assert m["thresholds"]["cpu_percent"] == {"warn": 60.0, "crit": 70.0}
    assert m["thresholds"]["ram_percent"]["warn"] == 85.0


def test_operating_mode_persists_across_restart():
    store = MemoryStore()
    c1 = TestClient(create_app(S, store))
    assert c1.post("/api/v1/simulator/mode", json={"mode": "observe"}, headers={"X-API-Key": "dash-key"}).status_code == 200
    c2 = TestClient(create_app(S, store))  # same store = restarted backend
    assert c2.get("/api/v1/simulator/status", headers={"X-API-Key": "dash-key"}).json()["operating_mode"] == "observe"


def test_investigation_streams_real_progress_steps(client):
    import queue
    import threading
    client.post("/api/v1/simulator/step", json={"steps": 21}, headers=HDR)
    with client.websocket_connect("/ws/live?api_key=dash-key") as ws:
        ws.receive_json()
        q = queue.Queue()

        def reader():
            while True:
                try:
                    q.put(ws.receive_json())
                except Exception:
                    return
        threading.Thread(target=reader, daemon=True).start()
        r = client.post("/api/v1/incidents/analyze", json={"machine_id": "sim-db-01"}, headers=HDR)
        assert r.status_code == 200
        stages = []
        while True:
            msg = q.get(timeout=5)
            if msg["type"] == "investigation_progress":
                stages.append(msg["payload"]["stage"])
            if msg["type"] == "incident":
                break
        assert stages[0] == "snapshot" and "tool" in stages and stages[-1] == "saved"


def test_resolve_can_be_undone(client):
    client.post("/api/v1/simulator/step", json={"steps": 21}, headers=HDR)
    client.post("/api/v1/simulator/inject", json={"machine_id": "sim-db-01", "fault_type": "cpu_saturation", "intensity": 1.0}, headers=HDR)
    client.post("/api/v1/simulator/step", json={"steps": 8}, headers=HDR)
    alert = next(a for a in client.get("/api/v1/alerts", headers=HDR).json()["alerts"] if a["status"] != "RESOLVED")
    client.post(f"/api/v1/alerts/{alert['alert_id']}/resolve", headers=HDR)
    r = client.post(f"/api/v1/alerts/{alert['alert_id']}/reopen", json={"status": alert["status"]}, headers=HDR)
    assert r.status_code == 200 and r.json()["status"] == alert["status"]
