from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from wallet.ai.interfaces import AIRateLimited
from wallet.infra.log import get_logger

logger = get_logger("ai.retry")

T = TypeVar("T")

# Pauses before each retry of a transient failure (overload, rate limit, network).
RETRY_DELAYS = (3, 5, 7)


async def with_retries(call: Callable[[], Awaitable[T]], service: str) -> T:
    for delay in RETRY_DELAYS:
        try:
            return await call()
        except AIRateLimited as e:
            logger.warning("%s transient failure, retry in %ss: %s", service, delay, e)
            await asyncio.sleep(delay)
    return await call()
