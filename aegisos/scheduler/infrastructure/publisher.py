"""
No-op event publisher implementation.

A simple pass-through publisher used during development and unit testing
when a real Redis Event Bus is not yet wired. Logs events at DEBUG level
for observability in development mode.
"""

from __future__ import annotations

import logging

from aegisos.scheduler.application.interfaces import IEventPublisher

logger = logging.getLogger(__name__)


class NoOpEventPublisher(IEventPublisher):
    """
    Development-mode event publisher that logs events without side effects.

    Replace with a RedisEventPublisher in production deployments.
    """

    async def publish(self, event: object) -> None:
        """Log the event and do nothing else."""
        logger.debug("Event published (no-op): %s", repr(event))
