"""
API request guards: optional Bearer auth and a per-IP sliding window.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from threading import Lock

from fastapi import HTTPException, Request

from config import API_RATE_LIMIT_PER_MINUTE, API_TOKEN

_hits: dict[str, deque[float]] = defaultdict(deque)
_lock = Lock()


def require_api_token(request: Request) -> None:
    """Reject POST tools if API_TOKEN is configured and the Bearer header does not match."""
    if not API_TOKEN:
        return
    header = request.headers.get("Authorization") or ""
    expected = f"Bearer {API_TOKEN}"
    if header != expected:
        raise HTTPException(status_code=401, detail="Missing or invalid API token")


def enforce_rate_limit(request: Request) -> None:
    """Drop clients that exceed API_RATE_LIMIT_PER_MINUTE on mutating routes."""
    limit = max(1, API_RATE_LIMIT_PER_MINUTE)
    client = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _lock:
        q = _hits[client]
        while q and now - q[0] > 60.0:
            q.popleft()
        if len(q) >= limit:
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded ({limit} requests per minute)",
            )
        q.append(now)
