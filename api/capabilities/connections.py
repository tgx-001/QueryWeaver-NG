"""Opaque, process-local connection reference registry."""

from __future__ import annotations

import secrets
from contextlib import asynccontextmanager, contextmanager
from threading import RLock
from typing import AsyncIterator, Iterator, Protocol, runtime_checkable


class ConnectionRefError(ValueError):
    """Stable connection reference error without URL/credential details."""

    def __init__(self, code: str, public_message: str):
        self.code = code
        self.public_message = public_message[:256]
        super().__init__(self.public_message)

    def __repr__(self) -> str:
        return f"ConnectionRefError(code={self.code!r}, public_message={self.public_message!r})"


@runtime_checkable
class ConnectionResolver(Protocol):
    """Resolver boundary injected by a request/process capability owner."""

    def register(self, url: str) -> str: ...

    def resolve(self, connection_ref: str) -> str: ...

    def remove(self, connection_ref: str) -> bool: ...


class OpaqueConnectionRegistry:
    """Thread-safe map whose public representation contains refs only."""

    def __init__(self) -> None:
        self._connections: dict[str, str] = {}
        self._lock = RLock()

    def register(self, url: str) -> str:
        if not isinstance(url, str) or not url.strip():
            raise ConnectionRefError("invalid_connection_url", "Connection URL must not be empty")
        with self._lock:
            while True:
                reference = f"conn_{secrets.token_urlsafe(18)}"
                if reference not in self._connections:
                    self._connections[reference] = url
                    return reference

    def resolve(self, connection_ref: str) -> str:
        if not isinstance(connection_ref, str) or not connection_ref:
            raise ConnectionRefError("invalid_connection_ref", "Connection reference is invalid")
        with self._lock:
            try:
                return self._connections[connection_ref]
            except KeyError as exc:
                raise ConnectionRefError("connection_ref_not_found", "Connection reference was not found") from exc

    def remove(self, connection_ref: str) -> bool:
        with self._lock:
            return self._connections.pop(connection_ref, None) is not None

    def clear(self) -> None:
        with self._lock:
            self._connections.clear()

    def to_dict(self) -> dict[str, object]:
        with self._lock:
            return {"count": len(self._connections), "refs": sorted(self._connections)}

    def __repr__(self) -> str:
        with self._lock:
            return f"OpaqueConnectionRegistry(count={len(self._connections)})"

    @contextmanager
    def scoped(self, url: str) -> Iterator[str]:
        """Register a URL for one synchronous scope and always remove it."""

        reference = self.register(url)
        try:
            yield reference
        finally:
            self.remove(reference)

    @asynccontextmanager
    async def ascoped(self, url: str) -> AsyncIterator[str]:
        """Async counterpart for request-scoped capability ownership."""

        reference = self.register(url)
        try:
            yield reference
        finally:
            self.remove(reference)


__all__ = ["ConnectionRefError", "ConnectionResolver", "OpaqueConnectionRegistry"]
