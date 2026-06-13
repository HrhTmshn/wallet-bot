from __future__ import annotations

from wallet.ai.interfaces import (
    AIBadResponse,
    AIProviderError,
    AIRateLimited,
    IntentExtractor,
)
from wallet.ai.schemas import ChatContext, ExtractedIntent
from wallet.infra.log import get_logger

logger = get_logger("ai.router")


class FallbackIntentExtractor:
    def __init__(self, primary: IntentExtractor, fallback: IntentExtractor):
        self._primary = primary
        self._fallback = fallback

    async def extract(self, text: str, ctx: ChatContext) -> ExtractedIntent:
        try:
            result = await self._primary.extract(text, ctx)
            logger.debug("extract via primary: n_tx=%d confidence=%.2f",
                         len(result.transactions), result.confidence)
            return result
        except (AIRateLimited, AIBadResponse, AIProviderError) as e:
            logger.warning("primary failed (%s), falling back: %s", type(e).__name__, e)
            result = await self._fallback.extract(text, ctx)
            logger.debug("extract via fallback: n_tx=%d confidence=%.2f",
                         len(result.transactions), result.confidence)
            return result
