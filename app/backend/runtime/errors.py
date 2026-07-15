"""Provider exception to safe normalized runtime error mapping."""

import asyncio
import urllib.error

from app.backend.runtime.contracts import RuntimeErrorCode, RuntimeErrorInfo


class RuntimeErrorMapper:
    @staticmethod
    def map(
        error: BaseException,
        *,
        runtime_id: str,
        model_id: str | None = None,
        request_id: str | None = None,
        default_code: RuntimeErrorCode = RuntimeErrorCode.INTERNAL_RUNTIME_ERROR,
    ) -> RuntimeErrorInfo:
        code = default_code
        retryable = False
        fallback = True
        message = "The selected AI runtime could not complete the request."
        if isinstance(error, urllib.error.HTTPError):
            if error.code in {401, 403}:
                code, message = RuntimeErrorCode.AUTHENTICATION_FAILED, "Runtime authentication failed."
            elif error.code == 404:
                code, message = RuntimeErrorCode.MODEL_NOT_INSTALLED, "The configured model is not installed."
            elif error.code == 429:
                code, retryable, message = RuntimeErrorCode.RATE_LIMITED, True, "The runtime is rate limited."
            elif error.code >= 500:
                code, retryable, message = RuntimeErrorCode.RUNTIME_UNAVAILABLE, True, "The AI runtime is unavailable."
        elif isinstance(error, asyncio.CancelledError):
            code, fallback, message = RuntimeErrorCode.REQUEST_CANCELLED, False, "The AI request was cancelled."
        elif isinstance(error, TimeoutError | asyncio.TimeoutError):
            code, retryable, message = RuntimeErrorCode.REQUEST_TIMEOUT, True, "The AI runtime timed out."
        elif isinstance(error, ConnectionError | urllib.error.URLError | OSError):
            code, retryable, message = RuntimeErrorCode.CONNECTION_FAILED, True, "The AI runtime is unavailable."
        return RuntimeErrorInfo(
            code=code,
            user_message=message,
            internal_diagnostic=f"{type(error).__name__}: {error}",
            runtime_id=runtime_id,
            model_id=model_id,
            request_id=request_id,
            retryable=retryable,
            fallback_allowed=fallback,
        ).with_cause(error)
