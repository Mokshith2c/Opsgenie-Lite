import os
from datetime import timedelta
from backend.services.health import evaluate_health, score_metrics
from backend.security.auth import RateLimiter, hash_token, new_agent_token
from backend.database.store import MemoryStore, utcnow
from backend.config import Settings, _load_dotenv


def test_health_thresholds():
    score, status, reasons = score_metrics({"cpu_percent": 97, "ram_percent": 50, "disk_percent": 86})
    assert status == "CRITICAL" and score == 100 - 35 - 15 and len(reasons) == 2


def test_no_data_and_stale_never_guess():
    assert evaluate_health(None, None, 45)[0] == "NO_DATA"
    old = utcnow() - timedelta(seconds=300)
    st, score, _ = evaluate_health({"cpu_percent": 5}, old, 45)
    assert st == "OFFLINE" and score is None


def test_healthy():
    st, score, _ = evaluate_health({"cpu_percent": 10, "ram_percent": 30, "disk_percent": 40}, utcnow(), 45)
    assert st == "HEALTHY" and score == 100


def test_tokens_hashed_and_unique():
    a, b = new_agent_token(), new_agent_token()
    assert a != b and hash_token(a) != a and len(hash_token(a)) == 64


def test_rate_limiter():
    rl = RateLimiter(3)
    assert [rl.allow("k", t) for t in (0, 1, 2, 3)] == [True, True, True, False]
    assert rl.allow("k", 62)  # window slides


def test_memory_store_roundtrip():
    s = MemoryStore()
    s.create_machine({"machine_id": "m1"})
    t0 = utcnow()
    s.insert_metric({"machine_id": "m1", "timestamp": t0 - timedelta(seconds=5), "cpu_percent": 1})
    s.insert_metric({"machine_id": "m1", "timestamp": t0, "cpu_percent": 2})
    assert s.latest_metric("m1")["cpu_percent"] == 2
    assert len(s.metric_history("m1", t0 - timedelta(minutes=1), 10)) == 2


def test_production_requires_real_secrets():
    import pytest
    s = Settings("production", "127.0.0.1", 8000, "memory", "", "", "CHANGE_ME", "x", "observe", False, 14, 45, 120)
    with pytest.raises(ValueError):
        s.validate()


def test_development_also_refuses_placeholder_keys():
    import pytest
    s = Settings("development", "127.0.0.1", 8000, "memory", "", "", "CHANGE_ME", "x", "observe", False, 14, 45, 120)
    with pytest.raises(ValueError):
        s.validate()


def test_default_groq_model_uses_a_current_model_id():
    settings = Settings(
        "development", "127.0.0.1", 8000, "memory", "", "",
        "dash", "enroll", "observe", False, 14, 45, 120,
    )
    assert settings.groq_model == "openai/gpt-oss-120b"


def test_dotenv_fills_empty_environment_values_and_preserves_set_values(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("OPS_TEST_EMPTY=from-file\nOPS_TEST_SET=from-file\n", encoding="utf-8")
    monkeypatch.setenv("OPS_TEST_EMPTY", "")
    monkeypatch.setenv("OPS_TEST_SET", "from-environment")

    _load_dotenv(env_file)

    assert os.environ["OPS_TEST_EMPTY"] == "from-file"
    assert os.environ["OPS_TEST_SET"] == "from-environment"
