"""BD AI provider overload handling: retry before failing over."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi import HTTPException

from app.modules.bd_ai import providers


class _Client:
    """Stand-in for httpx.AsyncClient returning queued status codes."""

    def __init__(self, statuses: list[int]) -> None:
        self.statuses = list(statuses)
        self.calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, headers=None, json=None):
        self.calls += 1
        status = self.statuses.pop(0)
        return httpx.Response(status, json={"ok": True}, request=httpx.Request("POST", url))


@pytest.fixture()
def setup(monkeypatch):
    providers._cooldowns.clear()
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(providers.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(
        providers,
        "configured_providers",
        lambda: [providers.Provider("gemini", "test-model", "key")],
    )
    monkeypatch.setattr(
        providers,
        "build_request",
        lambda *a, **k: ("https://example.invalid/ai", {}, {}),
    )
    yield sleeps
    providers._cooldowns.clear()


def _run(monkeypatch, statuses):
    client = _Client(statuses)
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda timeout: client)
    result = asyncio.run(
        providers.request_json({}, "", {}, validate=lambda p, r: "valid")
    )
    return result, client


def test_overload_is_retried_and_then_succeeds(setup, monkeypatch):
    result, client = _run(monkeypatch, [503, 503, 200])
    assert result == "valid"
    assert client.calls == 3
    assert setup == list(providers.TRANSIENT_RETRY_DELAYS)
    assert not providers._cooldowns


def test_persistent_overload_fails_with_short_cooldown(setup, monkeypatch):
    with pytest.raises(HTTPException) as error:
        _run(monkeypatch, [503, 503, 503])
    assert error.value.status_code == 503
    assert "gemini: overloaded (503)" in error.value.detail
    (until, status), = providers._cooldowns.values()
    assert status == 503
    remaining = until - providers.time.monotonic()
    assert 0 < remaining <= providers.TRANSIENT_COOLDOWN_SECONDS


def test_rate_limit_is_not_retried(setup, monkeypatch):
    with pytest.raises(HTTPException) as error:
        _run(monkeypatch, [429])
    assert error.value.status_code == 429
    assert "gemini: request limit reached (429)" in error.value.detail
    assert setup == []
