"""In-memory WebSocket broadcast hub for live dashboard updates."""
from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any
from fastapi import WebSocket


def _json_safe(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_safe(v) for v in obj]
    return obj


class LiveHub:
    """Tracks active WebSocket subscribers and broadcasts events safely."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        # Event loop that owns the WebSocket connections; captured at startup so that
        # sync endpoints (run in worker threads) can still schedule broadcasts.
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket) -> None:
        if self.loop is None:
            self.loop = asyncio.get_running_loop()
        await ws.accept()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self._clients:
            return
        message = _json_safe({"type": event_type, "payload": payload})
        stale: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._clients.discard(ws)

    def broadcast_sync(self, event_type: str, payload: dict[str, Any]) -> None:
        """Fire-and-forget broadcast when called from sync FastAPI endpoints."""
        if not self._clients:
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            running.create_task(self.broadcast(event_type, payload))
        elif self.loop is not None and self.loop.is_running():
            # Called from a threadpool worker (sync FastAPI endpoint or simulator tick thread)
            asyncio.run_coroutine_threadsafe(self.broadcast(event_type, payload), self.loop)
