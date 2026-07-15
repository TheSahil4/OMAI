"""Small network-free runtime fixtures."""

import asyncio
from collections.abc import AsyncIterator, Mapping
from typing import Any


class FakeTransport:
    def __init__(self, routes: dict[str, Mapping[str, Any] | BaseException] | None = None) -> None:
        self.routes = routes or {}
        self.stream_items: list[Mapping[str, Any] | BaseException] = []
        self.calls: list[tuple[str, str, Mapping[str, object] | None, Mapping[str, str] | None]] = []

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        self.calls.append((method, url, payload, headers))
        response = self.routes.get(url, {})
        if isinstance(response, BaseException):
            raise response
        return response

    async def stream_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object],
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> AsyncIterator[Mapping[str, Any]]:
        self.calls.append((method, url, payload, headers))
        for item in self.stream_items:
            await asyncio.sleep(0)
            if isinstance(item, BaseException):
                raise item
            yield item


class SlowTransport(FakeTransport):
    async def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        self.calls.append((method, url, payload, headers))
        await asyncio.Event().wait()
        return {}
