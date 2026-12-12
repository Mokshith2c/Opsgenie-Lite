import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_redactor(rel: str):
    spec = importlib.util.spec_from_file_location("redactor_mod", ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_windows_and_ubuntu_redactors_strip_paths_and_secrets():
    for rel in (
        "monitoring-agents/windows-agent/redactor.py",
        "monitoring-agents/ubuntu-agent/redactor.py",
    ):
        r = _load_redactor(rel)
        assert r.redact_process_name(r"C:\Users\alice\secret\worker.exe") == "worker.exe"
        assert r.redact_process_name("/home/bob/private/daemon") == "daemon"
        masked = r.redact_text("Bearer ogl_super_secret_token_12345 user@example.com 10.0.0.42")
        assert "super_secret" not in masked
        assert "user@example.com" not in masked
        assert "10.0.0.42" not in masked
        assert "<REDACTED_TOKEN>" in masked
        assert "<REDACTED_EMAIL>" in masked
        assert "<REDACTED_IP>" in masked


def test_redact_payload_limits_and_sanitizes_processes():
    r = _load_redactor("monitoring-agents/ubuntu-agent/redactor.py")
    payload = {
        "cpu_percent": 15.2,
        "ram_percent": 40.0,
        "disk_percent": 50.0,
        "net_bytes_sent": 100,
        "net_bytes_recv": 200,
        "top_cpu_processes": [
            {"pid": i, "name": f"/home/alice/bin/proc{i}", "cpu_percent": 1.5, "memory_percent": 2.0, "cmdline": "SECRET"}
            for i in range(8)
        ],
        "top_mem_processes": [],
    }
    clean = r.redact_payload(payload)
    assert len(clean["top_cpu_processes"]) == 5
    for p in clean["top_cpu_processes"]:
        assert "cmdline" not in p
        assert "/" not in p["name"]
