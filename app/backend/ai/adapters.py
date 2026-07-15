"""Replaceable HTTP adapters for separately managed inference runtimes."""

import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any, Protocol, cast


class InferenceAdapter(Protocol):
    async def health(self) -> Mapping[str, Any]: ...
    async def invoke(self, path: str, payload: Mapping[str, object]) -> Mapping[str, Any]: ...


class AdapterUnavailableError(RuntimeError):
    """Raised when an optional runtime is absent or unhealthy."""


class HttpInferenceAdapter:
    def __init__(self, base_url: str | None, *, timeout: float, bearer_token: str | None = None) -> None:
        self.base_url = base_url.rstrip("/") if base_url else None
        self.timeout = timeout
        self.bearer_token = bearer_token

    async def health(self) -> Mapping[str, Any]:
        return await self._request("GET", "/health", None)

    async def invoke(self, path: str, payload: Mapping[str, object]) -> Mapping[str, Any]:
        return await self._request("POST", path, payload)

    async def _request(self, method: str, path: str, payload: Mapping[str, object] | None) -> Mapping[str, Any]:
        if self.base_url is None:
            raise AdapterUnavailableError("AI service is not configured")

        def send() -> Mapping[str, Any]:
            body = json.dumps(payload).encode() if payload is not None else None
            headers = {"Content-Type": "application/json"}
            if self.bearer_token:
                headers["Authorization"] = f"Bearer {self.bearer_token}"
            request = urllib.request.Request(f"{self.base_url}{path}", data=body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                    decoded = json.loads(response.read())
            except (OSError, TimeoutError, urllib.error.URLError, json.JSONDecodeError) as exc:
                raise AdapterUnavailableError("AI service request failed") from exc
            if not isinstance(decoded, dict):
                raise AdapterUnavailableError("AI service returned an invalid response")
            return cast(Mapping[str, Any], decoded)

        return await asyncio.to_thread(send)
