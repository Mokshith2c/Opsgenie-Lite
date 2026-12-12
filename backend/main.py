"""FastAPI entrypoint. Run from the project root:  uvicorn backend.main:app --reload"""
import asyncio
from dataclasses import replace
from contextlib import asynccontextmanager
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.routes import router, ws_router
from .config import load_settings
from .database.store import build_store
from .security.auth import RateLimiter
from .security.safety import SafetyEngine
from .services.alerts import AlertService
from .services.realtime import LiveHub
from .simulation.datacenter import DataCenterSimulator


def create_app(settings=None, store=None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.live_hub.loop = asyncio.get_running_loop()
        yield
        app.state.simulator.stop()

    app = FastAPI(
        title="OpsGenie-Lite API",
        version="1.0.0",
        lifespan=lifespan,
        description="Evidence-based, tool-using incident investigation for simulated data centers.",
    )
    app.state.settings = settings
    app.state.store = store or build_store(settings)
    # The operator's last mode choice (set from the dashboard) survives restarts
    saved_mode = app.state.store.get_setting("operating_mode")
    if saved_mode in ("observe", "simulate") and saved_mode != settings.operating_mode:
        app.state.settings = settings = replace(settings, operating_mode=saved_mode)
    app.state.limiter = RateLimiter(settings.rate_limit_per_minute)
    # Failed key attempts per client IP (enrollment, dashboard, WebSocket)
    app.state.auth_fail_limiter = RateLimiter(settings.auth_fail_limit_per_minute)
    app.state.detector = SimpleNamespace(min_samples=settings.baseline_min_samples)
    app.state.alert_service = AlertService()
    app.state.safety = SafetyEngine()
    app.state.simulator = DataCenterSimulator()
    app.state.live_hub = LiveHub()
    app.state.cached_evaluation = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["*"],
    )
    app.include_router(router)
    app.include_router(ws_router)
    return app


def get_app() -> FastAPI:
    return create_app()


app = None
try:  # import-time app for `uvicorn backend.main:app`
    import os
    if os.environ.get("OPSGENIE_NO_AUTOSTART") != "1":
        app = create_app()
except Exception as exc:  # surface a clear message instead of an opaque traceback
    raise SystemExit(f"Startup failed: {exc}")
