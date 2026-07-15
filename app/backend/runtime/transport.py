"""Small bounded HTTP transport isolated from runtime providers."""

import asyncio
import json
import threading
import urllib.error
import urllib.request
from collections.abc import AsyncIterator, Mapping
from typing import Any, Protocol, cast


class RuntimeTransport(Protocol):
    async def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> Mapping[str, Any]: ...

    def stream_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object],
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> AsyncIterator[Mapping[str, Any]]: ...


class UrllibRuntimeTransport:
    def __init__(self, *, max_response_bytes: int = 8_388_608) -> None:
        self.max_response_bytes = max_response_bytes

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> Mapping[str, Any]:
        def send() -> Mapping[str, Any]:
            request = self._request(method, url, payload, headers)
            with urllib.request.urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
                data = response.read(self.max_response_bytes + 1)
            if len(data) > self.max_response_bytes:
                raise ValueError("Runtime response exceeded configured size")
            decoded = json.loads(data)
            if not isinstance(decoded, dict):
                raise ValueError("Runtime returned a non-object response")
            return cast(Mapping[str, Any], decoded)

        return await asyncio.to_thread(send)

    async def stream_json(
        self,
        method: str,
        url: str,
        *,
        payload: Mapping[str, object],
        headers: Mapping[str, str] | None = None,
        timeout_seconds: float,
    ) -> AsyncIterator[Mapping[str, Any]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[Mapping[str, Any] | BaseException | None] = asyncio.Queue()
        stopped = threading.Event()

        def read() -> None:
            request = self._request(method, url, payload, headers)
            total = 0
            try:
                with urllib.request.urlopen(request, timeout=timeout_seconds) as response:  # noqa: S310
                    while not stopped.is_set():
                        line = response.readline()
                        if not line:
                            break
                        total += len(line)
                        if total > self.max_response_bytes:
                            raise ValueError("Runtime stream exceeded configured size")
                        stripped = line.strip()
                        if not stripped:
                            continue
                        if stripped.startswith(b"data:"):
                            stripped = stripped[5:].strip()
                        if stripped == b"[DONE]":
                            break
                        decoded = json.loads(stripped)
                        if not isinstance(decoded, dict):
                            raise ValueError("Malformed runtime stream item")
                        asyncio.run_coroutine_threadsafe(queue.put(cast(Mapping[str, Any], decoded)), loop).result()
            except BaseException as exc:
                asyncio.run_coroutine_threadsafe(queue.put(exc), loop).result()
            finally:
                asyncio.run_coroutine_threadsafe(queue.put(None), loop).result()

        thread = threading.Thread(target=read, name="omai-runtime-stream", daemon=True)
        thread.start()
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                if isinstance(item, BaseException):
                    raise item
                yield item
        finally:
            stopped.set()

    @staticmethod
    def _request(
        method: str,
        url: str,
        payload: Mapping[str, object] | None,
        headers: Mapping[str, str] | None,
    ) -> urllib.request.Request:
        body = json.dumps(payload).encode() if payload is not None else None
        safe_headers = {"Accept": "application/json", "Content-Type": "application/json", **(headers or {})}
        return urllib.request.Request(url, data=body, headers=safe_headers, method=method)
