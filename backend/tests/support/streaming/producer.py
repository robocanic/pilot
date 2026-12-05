"""Controllable event producer backed by the frozen outbound data model."""

from collections.abc import Sequence

from backend.app.agent import BaseAgentEventSink, OutboundStreamEvent


class FixtureEventProducer:
    """Write a deterministic fixture sequence through the production sink."""

    def __init__(
        self,
        sink: BaseAgentEventSink,
        events: Sequence[OutboundStreamEvent],
    ) -> None:
        self._sink = sink
        self._events = tuple(events)

    async def produce(self, *, start: int = 0, stop: int | None = None) -> tuple[str, ...]:
        """Produce a selected checkpoint range and return assigned Redis IDs."""
        selected = self._events[start:stop]
        return tuple([await self._sink.append(event) for event in selected])
