"""Allow-listed exception diagnostics for traces and evaluation records.

This module deliberately never calls ``str(error)`` and never serializes an
exception dictionary.  Provider messages and responses may contain URLs,
credentials or request data, so only stable type/code/status fields cross the
observability boundary.
"""

from __future__ import annotations

import re
from typing import Any, Optional


_SAFE_TOKEN = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,127}$")
_NON_RETRYABLE_TYPES = {
    "ModelAuthenticationError",
    "ModelQuotaError",
}
_RETRYABLE_TYPES = {
    "ConnectionError",
    "ModelRateLimitError",
    "ModelServiceError",
    "ModelTimeoutError",
    "TimeoutError",
}


def _cause(error: BaseException) -> BaseException:
    candidate = getattr(error, "cause", None)
    return candidate if isinstance(candidate, BaseException) else error


def _safe_token(value: Any) -> Optional[str]:
    if value is None:
        return None
    token = str(value)
    return token if _SAFE_TOKEN.fullmatch(token) else None


def _status_code(*errors: BaseException) -> Optional[int]:
    for error in errors:
        value = getattr(error, "status_code", None)
        if isinstance(value, int) and 100 <= value <= 599:
            return value
    return None


def safe_error_diagnostics(  # pylint: disable=too-many-branches
    error: Optional[BaseException], *, retryable: Optional[bool] = None,
) -> dict[str, Any]:
    """Return only non-sensitive, bounded diagnostic fields."""

    if error is None:
        return {}
    cause = _cause(error)
    cause_type = _safe_token(type(cause).__name__) or "Exception"
    status_code = _status_code(cause, error)

    provider_code = None
    for candidate in (cause, error):
        provider_code = _safe_token(getattr(candidate, "provider_code", None))
        if provider_code is None:
            provider_code = _safe_token(getattr(candidate, "code", None))
        if provider_code is not None:
            break

    if retryable is None:
        value = getattr(cause, "retryable", None)
        if isinstance(value, bool):
            retryable = value
    if retryable is None:
        if cause_type in _NON_RETRYABLE_TYPES:
            retryable = False
        elif cause_type in _RETRYABLE_TYPES:
            retryable = True
        elif status_code is not None:
            retryable = status_code in {408, 409, 425, 429} or status_code >= 500
        elif cause is not error and isinstance(getattr(error, "retryable", None), bool):
            retryable = error.retryable
        else:
            retryable = False

    result: dict[str, Any] = {
        "cause_type": cause_type,
        "retryable": bool(retryable),
    }
    if provider_code is not None:
        result["provider_code"] = provider_code
    if status_code is not None:
        result["status_code"] = status_code
    return result


__all__ = ["safe_error_diagnostics"]
