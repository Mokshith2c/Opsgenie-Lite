from datetime import datetime, timedelta, timezone

from backend.agents.remediation_agent import _memory_plan

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _mon(ram_series, procs, step_min=1.0, ram_now=None):
    history = [{"timestamp": T0 + timedelta(minutes=i * step_min), "ram_percent": v} for i, v in enumerate(ram_series)]
    latest = {"ram_percent": ram_now if ram_now is not None else ram_series[-1], "top_mem_processes": procs}
    return {"latest_metric": latest, "history": history, "thresholds": None}


BIG = [{"name": "java", "pid": 41, "memory_percent": 31.5}, {"name": "sshd", "pid": 7, "memory_percent": 0.4}]


def test_rising_ram_with_dominant_process_restarts_that_process():
    plan = _memory_plan(_mon([70 + i * 0.5 for i in range(20)], BIG))  # +30 points/hour
    assert plan["actions"] == ["inspect_only", "restart_noncritical_service", "raise_alert"]
    assert "java" in plan["overrides"]["restart_noncritical_service"]["description"]
    assert plan["analysis"]["leak_like"] is True
    assert plan["analysis"]["minutes_to_critical"] is not None


def test_steady_high_ram_does_not_suggest_restart():
    plan = _memory_plan(_mon([88.0 + (0.01 if i % 2 else 0) for i in range(20)], BIG))
    assert plan["actions"] == ["inspect_only", "clear_temp_cache"]
    assert plan["analysis"]["leak_like"] is False


def test_critical_ram_without_dominant_process_clears_cache_and_alerts():
    small = [{"name": "a", "pid": 1, "memory_percent": 2.0}]
    plan = _memory_plan(_mon([96.0] * 20, small))
    assert plan["actions"] == ["inspect_only", "clear_temp_cache", "raise_alert"]


def test_no_history_is_reported_honestly():
    plan = _memory_plan(_mon([90.0] * 3, BIG))
    assert plan["analysis"]["growth_pp_per_hour"] is None
    assert any("not enough history" in c for c in plan["checks"])


def test_checks_name_the_real_process():
    plan = _memory_plan(_mon([70 + i * 0.5 for i in range(20)], BIG))
    assert any("'java' (pid 41)" in c for c in plan["checks"])
