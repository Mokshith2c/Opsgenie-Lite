import os
os.environ["OPSGENIE_NO_AUTOSTART"] = "1"
import pytest
from fastapi.testclient import TestClient
from backend.config import Settings
from backend.database.store import MemoryStore
from backend.main import create_app

S = Settings("development", "127.0.0.1", 8000, "memory", "", "", "dash-key", "enroll-key",
             "observe", False, 14, 45, 120)


@pytest.fixture()
def client():
    return TestClient(create_app(S, MemoryStore()))


def _register(c, **kw):
    body = {"hostname": "laptop", "os_name": "Windows 11", "platform": "windows", **kw}
    return c.post("/api/v1/machines/register", json=body, headers={"X-Enrollment-Key": "enroll-key"})


SAMPLE = {"cpu_percent": 12.5, "ram_percent": 40, "disk_percent": 55,
          "net_bytes_sent": 100, "net_bytes_recv": 200}


def test_full_flow_and_sensor_unavailable(client):
    r = _register(client); assert r.status_code == 200
    mid, tok = r.json()["machine_id"], r.json()["agent_token"]
    assert client.post("/api/v1/metrics", json=SAMPLE, headers={"Authorization": f"Bearer {tok}"}).status_code == 202
    h = client.get(f"/api/v1/machines/{mid}/health", headers={"X-API-Key": "dash-key"}).json()
    assert h["status"] == "HEALTHY" and h["temperature"] == "Sensor unavailable" and h["data_source"] == "REAL"
    hist = client.get(f"/api/v1/machines/{mid}/metrics", headers={"X-API-Key": "dash-key"}).json()
    assert hist["count"] == 1


def test_auth_enforced(client):
    assert _register(client).status_code == 200
    assert client.post("/api/v1/machines/register", json={"hostname": "a", "os_name": "b", "platform": "linux"},
                       headers={"X-Enrollment-Key": "bad"}).status_code == 401
    assert client.post("/api/v1/metrics", json=SAMPLE, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/v1/machines").status_code == 401


def test_validation_and_vm_host_link(client):
    host = _register(client).json()["machine_id"]
    vm = _register(client, hostname="ubuntu", platform="linux", host_machine_id=host).json()["machine_id"]
    h = client.get(f"/api/v1/machines/{vm}/health", headers={"X-API-Key": "dash-key"}).json()
    assert h["shares_resources_with"] == host
    tok = _register(client).json()["agent_token"]
    bad = dict(SAMPLE, cpu_percent=150)
    assert client.post("/api/v1/metrics", json=bad, headers={"Authorization": f"Bearer {tok}"}).status_code == 422
