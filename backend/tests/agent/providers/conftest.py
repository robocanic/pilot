"""No-network guard for provider unit tests."""

from collections.abc import Iterator

import httpx
import pytest
from _pytest.monkeypatch import MonkeyPatch


@pytest.fixture(autouse=True)
def forbid_http(monkeypatch: MonkeyPatch) -> Iterator[None]:
    def fail_sync_send(
        self: httpx.Client,
        request: httpx.Request,
        **kwargs: object,
    ) -> httpx.Response:
        del self, request, kwargs
        raise AssertionError("provider tests must not issue HTTP requests")

    async def fail_async_send(
        self: httpx.AsyncClient,
        request: httpx.Request,
        **kwargs: object,
    ) -> httpx.Response:
        del self, request, kwargs
        raise AssertionError("provider tests must not issue HTTP requests")

    monkeypatch.setattr(httpx.Client, "send", fail_sync_send)
    monkeypatch.setattr(httpx.AsyncClient, "send", fail_async_send)
    yield
