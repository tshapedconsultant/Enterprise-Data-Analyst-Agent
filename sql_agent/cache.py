"""
Caching layer for the SQL pipeline.

Caches two expensive things:

* **question -> SQL** - skips planning + generation (and the associated LLM
  calls) when the same natural-language question is asked again.
* **schema lookups** - the compressed schema rendering reused across requests.

Two interchangeable backends are provided behind a single :class:`CacheBackend`
protocol:

* :class:`InMemoryCache` - process-local dict with TTL; the zero-dependency
  default, ideal for a single process / demo.
* :class:`RedisCache` - shared, cross-process cache for horizontally scaled
  deployments. Redis is optional; if the client or server is unavailable the
  factory transparently falls back to the in-memory backend.
"""

from __future__ import annotations

import hashlib
import time
from typing import Optional, Protocol

from sql_agent.config import CACHE_BACKEND, CACHE_TTL_SECONDS, REDIS_URL


def make_question_key(question: str, schema_fingerprint: str = "") -> str:
    """Build a stable cache key for a question against a given schema version.

    The schema fingerprint is included so a schema change automatically
    invalidates stale question->SQL entries.
    """
    digest = hashlib.sha256(
        f"{schema_fingerprint}::{question.strip().lower()}".encode("utf-8")
    ).hexdigest()
    return f"sqlagent:q2sql:{digest}"


class CacheBackend(Protocol):
    """Minimal get/set interface shared by all cache backends."""

    def get(self, key: str) -> Optional[str]: ...
    def set(self, key: str, value: str, ttl: int = CACHE_TTL_SECONDS) -> None: ...


class InMemoryCache:
    """Process-local TTL cache. Not shared across processes."""

    def __init__(self) -> None:
        self._store: dict[str, tuple[float, str]] = {}

    def get(self, key: str) -> Optional[str]:
        entry = self._store.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at < time.time():
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: str, ttl: int = CACHE_TTL_SECONDS) -> None:
        self._store[key] = (time.time() + ttl, value)

    def clear(self) -> None:
        self._store.clear()


class RedisCache:
    """Shared cache backed by Redis. Used for multi-process deployments."""

    def __init__(self, url: str = REDIS_URL) -> None:
        import redis  # imported lazily so redis is an optional dependency

        self._client = redis.Redis.from_url(url, decode_responses=True)
        # Fail fast so the factory can fall back if the server is unreachable.
        self._client.ping()

    def get(self, key: str) -> Optional[str]:
        return self._client.get(key)

    def set(self, key: str, value: str, ttl: int = CACHE_TTL_SECONDS) -> None:
        self._client.set(key, value, ex=ttl)


def get_cache(backend: str = CACHE_BACKEND) -> CacheBackend:
    """
    Return a cache backend, falling back to in-memory if Redis is unavailable.

    This keeps the pipeline runnable everywhere: Redis is a performance
    optimisation, never a hard requirement.
    """
    if backend == "redis":
        try:
            return RedisCache()
        except Exception:
            # redis not installed or server unreachable -> degrade gracefully.
            return InMemoryCache()
    return InMemoryCache()
