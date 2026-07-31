"""Sanitized structured logging for optional AI infrastructure."""

import logging
from collections.abc import Mapping

_SENSITIVE_KEYS = {
    "api_key",
    "audio",
    "authorization",
    "documents",
    "messages",
    "password",
    "prompt",
    "response",
    "secret",
    "system_prompt",
    "token",
    "value",
    "text",
    "clipboard",
}


class SystemLog:
    """Emit structured metadata without prompt, credential, or audio content."""

    def __init__(self, name: str) -> None:
        self._logger = logging.getLogger(name)

    def event(self, event: str, *, level: int = logging.INFO, metadata: Mapping[str, object] | None = None) -> None:
        safe = {
            key: value
            for key, value in (metadata or {}).items()
            if key.lower() not in _SENSITIVE_KEYS and isinstance(value, str | int | float | bool | type(None))
        }
        self._logger.log(level, event, extra={"event": event, "metadata": safe})

    def failure(self, event: str, error: BaseException, *, metadata: Mapping[str, object] | None = None) -> None:
        safe = dict(metadata or {})
        safe["error_type"] = type(error).__name__
        self.event(event, level=logging.ERROR, metadata=safe)
