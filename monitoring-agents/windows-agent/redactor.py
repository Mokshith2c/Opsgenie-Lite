"""Local privacy redactor for OpsGenie-Lite monitoring agents.

All redaction happens strictly BEFORE metrics leave the host machine:
- Process paths are stripped to their executable basename (no full paths or usernames).
- Command lines, environment variables, usernames, cwd, and socket IPs are never collected.
- Any accidental email, IPv4, home directory, or token/secret pattern in strings is masked.
"""
from __future__ import annotations

import os
import re
from typing import Any

_RE_WIN_USER_PATH = re.compile(r"[A-Za-z]:\\Users\\[^\\\s]+", re.IGNORECASE)
_RE_NIX_USER_PATH = re.compile(r"/(?:home|Users)/[^/\s]+")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_RE_SECRET = re.compile(
    r"(?:Bearer\s+[A-Za-z0-9._\-]+|ogl_[A-Za-z0-9_\-]{12,}|sk-[A-Za-z0-9_\-]{12,}|ghp_[A-Za-z0-9]{12,})",
    re.IGNORECASE,
)


def redact_text(value: str | None, max_len: int = 128) -> str:
    """Mask potentially sensitive substrings and enforce max length."""
    if not value:
        return "unknown"
    text = str(value).strip()
    text = _RE_WIN_USER_PATH.sub("<REDACTED_HOME>", text)
    text = _RE_NIX_USER_PATH.sub("<REDACTED_HOME>", text)
    text = _RE_SECRET.sub("<REDACTED_TOKEN>", text)
    text = _RE_EMAIL.sub("<REDACTED_EMAIL>", text)
    text = _RE_IPV4.sub("<REDACTED_IP>", text)
    return text[:max_len] or "unknown"


def redact_process_name(name: str | None, exe: str | None = None) -> str:
    """Return only the executable basename with sensitive patterns masked."""
    raw = (name or "").strip()
    if not raw and exe:
        raw = os.path.basename(exe.strip())
    # Handle either Windows or POSIX separators regardless of host OS
    base = raw.replace("\\", "/").rsplit("/", 1)[-1]
    return redact_text(base, max_len=128)


def redact_process_entry(proc: dict[str, Any]) -> dict[str, Any]:
    """Produce a schema-safe, locally redacted ProcessInfo dictionary."""
    return {
        "name": redact_process_name(proc.get("name"), proc.get("exe")),
        "pid": int(proc.get("pid", 0)),
        "cpu_percent": round(max(0.0, float(proc.get("cpu_percent") or 0.0)), 2),
        "memory_percent": round(max(0.0, float(proc.get("memory_percent") or 0.0)), 2),
    }


def redact_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Sanitize an outgoing metric payload locally before HTTP transmission."""
    clean = dict(payload)
    clean["top_cpu_processes"] = [
        redact_process_entry(p) for p in payload.get("top_cpu_processes", [])[:5]
    ]
    clean["top_mem_processes"] = [
        redact_process_entry(p) for p in payload.get("top_mem_processes", [])[:5]
    ]
    return clean
