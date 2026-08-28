"""Tests for API auth and rate limiting."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import guards


def _request(host="127.0.0.1", authorization=None):
    headers = {}
    if authorization is not None:
        headers["Authorization"] = authorization
    return SimpleNamespace(
        client=SimpleNamespace(host=host),
        headers=headers,
    )


def test_no_token_configured_allows_request(monkeypatch):
    monkeypatch.setattr(guards, "API_TOKEN", "")
    guards.require_api_token(_request())


def test_token_required_rejects_missing_header(monkeypatch):
    monkeypatch.setattr(guards, "API_TOKEN", "secret-token")
    with pytest.raises(HTTPException) as exc:
        guards.require_api_token(_request())
    assert exc.value.status_code == 401


def test_token_required_accepts_bearer(monkeypatch):
    monkeypatch.setattr(guards, "API_TOKEN", "secret-token")
    guards.require_api_token(_request(authorization="Bearer secret-token"))


def test_rate_limit_trips(monkeypatch):
    monkeypatch.setattr(guards, "API_RATE_LIMIT_PER_MINUTE", 2)
    guards._hits.clear()
    req = _request(host="203.0.113.9")
    guards.enforce_rate_limit(req)
    guards.enforce_rate_limit(req)
    with pytest.raises(HTTPException) as exc:
        guards.enforce_rate_limit(req)
    assert exc.value.status_code == 429
