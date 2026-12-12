"""Authentication helpers: hashed agent tokens, dashboard API key, rate limiting."""
import hashlib
import hmac
import secrets
import time
from collections import defaultdict, deque


def new_agent_token() -> str:
    return "ogl_" + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class RateLimiter:
    """Sliding-window limiter, per key, in memory (single-process prototype)."""

    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, deque] = defaultdict(deque)

    def is_blocked(self, key: str, now: float | None = None) -> bool:
        """True when key already used its budget in the last minute (does not record a hit)."""
        now = time.monotonic() if now is None else now
        q = self._hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        return len(q) >= self.per_minute

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        q = self._hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True
