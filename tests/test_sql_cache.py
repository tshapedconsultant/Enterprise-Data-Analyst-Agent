"""Tests for the caching layer (sql_agent.cache)."""

import time

from sql_agent.cache import InMemoryCache, get_cache, make_question_key


def test_question_key_is_stable_and_normalized():
    a = make_question_key("Top region by revenue", "schemav1")
    b = make_question_key("  top region by revenue  ", "schemav1")
    assert a == b  # case + whitespace insensitive


def test_question_key_varies_with_schema():
    a = make_question_key("q", "schemav1")
    b = make_question_key("q", "schemav2")
    assert a != b  # schema change invalidates entries


def test_in_memory_set_get():
    cache = InMemoryCache()
    cache.set("k", "v", ttl=60)
    assert cache.get("k") == "v"
    assert cache.get("missing") is None


def test_in_memory_ttl_expiry():
    cache = InMemoryCache()
    cache.set("k", "v", ttl=0)
    time.sleep(0.01)
    assert cache.get("k") is None


def test_get_cache_defaults_to_memory():
    cache = get_cache("memory")
    assert isinstance(cache, InMemoryCache)


def test_get_cache_redis_falls_back_when_unavailable():
    # No Redis server in CI -> must degrade to in-memory, never raise.
    cache = get_cache("redis")
    cache.set("k", "v", ttl=10)
    assert cache.get("k") == "v"
