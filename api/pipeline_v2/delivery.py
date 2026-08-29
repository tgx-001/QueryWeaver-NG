"""Explicit client-authorized delivery events, separate from internal trace."""
# pylint: disable=duplicate-code

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import threading
from types import MappingProxyType
from typing import Any, AsyncIterator, Mapping, Optional, Protocol, runtime_checkable


def _deep_freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _deep_freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(_deep_freeze(item) for item in value)
    return value


def _deep_thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _deep_thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_deep_thaw(item) for item in value]
    return value


class DeliveryEventSequence:
    """Thread-safe allocator for the client delivery channel."""

    def __init__(self, start: int = 0):
        self._next_value = start
        self._lock = threading.Lock()

    def next(self) -> int:
        with self._lock:
            self._next_value += 1
            return self._next_value


_GLOBAL_DELIVERY_SEQUENCE = DeliveryEventSequence()


@dataclass(frozen=True, slots=True)
class DeliveryEvent:
    """Authorized event whose payload is exposed only by explicit delivery."""

    type: str
    stage: str
    request_id: str
    sequence: int
    occurred_at: datetime
    final_response: bool = False
    payload: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not self.type or not self.stage or not self.request_id:
            raise ValueError("delivery event type, stage and request_id are required")
        if self.sequence < 0:
            raise ValueError("delivery event sequence must be non-negative")
        occurred_at = self.occurred_at
        if occurred_at.tzinfo is None:
            occurred_at = occurred_at.replace(tzinfo=timezone.utc)
        object.__setattr__(self, "occurred_at", occurred_at)
        object.__setattr__(self, "payload", _deep_freeze(dict(self.payload)))

    def __repr__(self) -> str:
        return (
            f"DeliveryEvent(type={self.type!r}, stage={self.stage!r}, "
            f"sequence={self.sequence!r})"
        )

    @classmethod
    def create(  # pylint: disable=too-many-arguments
        cls,
        event_type: str,
        stage: str,
        request_id: str,
        payload: Optional[Mapping[str, Any]] = None,
        *,
        final_response: bool = False,
        allocator: Optional[DeliveryEventSequence] = None,
        occurred_at: Optional[datetime] = None,
    ) -> "DeliveryEvent":
        sequence = (allocator or _GLOBAL_DELIVERY_SEQUENCE).next()
        return cls(
            type=event_type,
            stage=stage,
            request_id=request_id,
            sequence=sequence,
            occurred_at=occurred_at or datetime.now(timezone.utc),
            final_response=final_response,
            payload=payload or {},
        )

    def with_sequence(self, sequence: int) -> "DeliveryEvent":
        return replace(self, sequence=sequence)

    def to_legacy_dict(self) -> dict[str, Any]:
        """Explicitly materialize the authorized payload for client delivery."""

        delivered = _deep_thaw(self.payload)
        delivered.update({
            "type": self.type,
            "stage": self.stage,
            "request_id": self.request_id,
            "sequence": self.sequence,
            "occurred_at": self.occurred_at.isoformat(),
            "final_response": self.final_response,
        })
        return delivered


@runtime_checkable
class DeliveryEventSink(Protocol):
    """Separate sink contract for payload-authorized client events."""

    async def emit(self, event: DeliveryEvent) -> None: ...


class NoOpDeliveryEventSink:
    """Discard delivery events when a caller does not request streaming."""

    async def emit(self, event: DeliveryEvent) -> None:
        del event


class BufferedDeliveryEventSink:
    """Thread-safe bounded delivery buffer."""

    def __init__(
        self,
        *,
        allocator: Optional[DeliveryEventSequence] = None,
        max_events: int = 1000,
    ):
        if max_events < 1:
            raise ValueError("max_events must be positive")
        self.allocator = allocator or DeliveryEventSequence()
        self.max_events = max_events
        self._events: list[DeliveryEvent] = []
        self._lock = threading.Lock()

    async def emit(self, event: DeliveryEvent) -> None:
        if not isinstance(event, DeliveryEvent):
            raise TypeError("BufferedDeliveryEventSink accepts DeliveryEvent only")
        with self._lock:
            stored = event.with_sequence(self.allocator.next())
            self._events.append(stored)
            if len(self._events) > self.max_events:
                del self._events[:len(self._events) - self.max_events]

    @property
    def events(self) -> tuple[DeliveryEvent, ...]:
        with self._lock:
            return tuple(self._events)


class QueueDeliveryEventSink:
    """Async queue sink supporting ordered close/cancel and streaming consume."""

    def __init__(
        self,
        *,
        allocator: Optional[DeliveryEventSequence] = None,
        maxsize: int = 0,
    ):
        if maxsize < 0:
            raise ValueError("maxsize must be non-negative")
        self.allocator = allocator or DeliveryEventSequence()
        self._queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=maxsize)
        self._lock = asyncio.Lock()
        self._closed = False
        self._cancelled = False
        self._sentinel_pending = False
        self._sentinel = object()

    async def emit(self, event: DeliveryEvent) -> None:
        if not isinstance(event, DeliveryEvent):
            raise TypeError("QueueDeliveryEventSink accepts DeliveryEvent only")
        async with self._lock:
            if self._closed:
                raise RuntimeError("delivery sink is closed")
            await self._queue.put(event.with_sequence(self.allocator.next()))

    async def close(self) -> None:
        """Close after all prior events without waiting on a full queue.

        A bounded queue may already contain the last event when the producer
        closes and no consumer is active.  ``put``-awaiting a sentinel while
        holding the lock would deadlock that producer forever.  We therefore
        enqueue the sentinel only when there is room and let ``consume``
        observe ``_sentinel_pending`` after draining the existing items.
        """

        async with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._queue.put_nowait(self._sentinel)
            except asyncio.QueueFull:
                self._sentinel_pending = True

    async def cancel(self) -> None:
        """Stop accepting new events while preserving already queued events."""

        async with self._lock:
            if self._closed:
                return
            self._cancelled = True
            self._closed = True
            try:
                self._queue.put_nowait(self._sentinel)
            except asyncio.QueueFull:
                self._sentinel_pending = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    async def consume(self) -> AsyncIterator[DeliveryEvent]:
        """Yield all queued events, including the final event before close."""

        while True:
            item = await self._queue.get()
            if item is self._sentinel:
                return
            yield item
            if self._closed and self._sentinel_pending and self._queue.empty():
                return


__all__ = [
    "BufferedDeliveryEventSink",
    "DeliveryEvent",
    "DeliveryEventSequence",
    "DeliveryEventSink",
    "NoOpDeliveryEventSink",
    "QueueDeliveryEventSink",
]
