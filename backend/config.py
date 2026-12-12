"""Central configuration. Reads environment variables (and a local .env file).
No secrets are hardcoded; placeholder keys are refused in every environment."""
import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        name = key.strip()
        if not os.environ.get(name):
            os.environ[name] = value.strip()


_load_dotenv(Path(__file__).resolve().parent.parent / ".env")


@dataclass(frozen=True)
class Settings:
    app_env: str
    api_host: str
    api_port: int
    storage_backend: str
    mongodb_uri: str
    mongodb_db: str
    dashboard_api_key: str
    agent_enrollment_key: str
    operating_mode: str
    real_remediation_enabled: bool
    metrics_retention_days: int
    agent_stale_seconds: int
    rate_limit_per_minute: int
    # Optional fields with defaults appended at the end to preserve positional construction
    baseline_min_samples: int = 20
    llm_provider: str = "groq"
    groq_api_key: str = ""
    groq_model: str = "openai/gpt-oss-120b"
    # Development convenience: if MongoDB is unreachable, run with the in-memory store (loud warning).
    # Never applies outside APP_ENV=development.
    memory_fallback: bool = True
    cors_origins: tuple = ("http://localhost:3000", "http://127.0.0.1:3000")
    auth_fail_limit_per_minute: int = 10

    def validate(self) -> None:
        if self.operating_mode not in {"observe", "simulate", "controlled"}:
            raise ValueError("OPERATING_MODE must be observe, simulate or controlled")
        if self.storage_backend not in {"mongo", "memory"}:
            raise ValueError("STORAGE_BACKEND must be mongo or memory")
        # Placeholder keys are refused in every environment: with the defaults anyone
        # who has read .env.example could enroll agents or use the dashboard.
        for name in ("dashboard_api_key", "agent_enrollment_key"):
            if getattr(self, name) in ("", "CHANGE_ME"):
                raise ValueError(f"{name.upper()} must be set (see .env.example)")


def load_settings() -> Settings:
    e = os.environ.get
    s = Settings(
        app_env=e("APP_ENV", "development"),
        api_host=e("API_HOST", "127.0.0.1"),
        api_port=int(e("API_PORT", "8000")),
        storage_backend=e("STORAGE_BACKEND", "mongo"),
        mongodb_uri=e("MONGODB_URI", "mongodb://127.0.0.1:27017"),
        mongodb_db=e("MONGODB_DB", "opsgenie_lite"),
        dashboard_api_key=e("DASHBOARD_API_KEY", "CHANGE_ME"),
        agent_enrollment_key=e("AGENT_ENROLLMENT_KEY", "CHANGE_ME"),
        operating_mode=e("OPERATING_MODE", "observe"),
        # Kept in Settings for compatibility with existing callers; real control is disabled.
        real_remediation_enabled=False,
        metrics_retention_days=int(e("METRICS_RETENTION_DAYS", "14")),
        agent_stale_seconds=int(e("AGENT_STALE_SECONDS", "45")),
        rate_limit_per_minute=int(e("RATE_LIMIT_PER_MINUTE", "120")),
        baseline_min_samples=int(e("BASELINE_MIN_SAMPLES", "20")),
        llm_provider=e("LLM_PROVIDER", "groq"),
        groq_api_key=e("GROQ_API_KEY", ""),
        groq_model=e("GROQ_MODEL", "openai/gpt-oss-120b"),
        memory_fallback=e("MEMORY_FALLBACK", "true").lower() == "true",
        cors_origins=tuple(
            o.strip() for o in e("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(",") if o.strip()
        ),
        auth_fail_limit_per_minute=int(e("AUTH_FAIL_LIMIT_PER_MINUTE", "10")),
    )
    s.validate()
    return s
