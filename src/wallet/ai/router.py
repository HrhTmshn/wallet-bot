from __future__ import annotations

from wallet.ai.interfaces import (
    AdviceGenerator,
    AIBadResponse,
    AIProviderError,
    AIRateLimited,
    IntentExtractor,
    SearchFilterExtractor,
)
from wallet.ai.schemas import ChatContext, ExtractedIntent, SearchFilter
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


class FallbackSearchFilterExtractor:
    def __init__(self, primary: SearchFilterExtractor, fallback: SearchFilterExtractor):
        self._primary = primary
        self._fallback = fallback

    async def extract_filter(self, text: str, ctx: ChatContext) -> SearchFilter:
        try:
            result = await self._primary.extract_filter(text, ctx)
            logger.debug("search filter via primary: %s", result.model_dump(exclude_none=True))
            return result
        except (AIRateLimited, AIBadResponse, AIProviderError) as e:
            logger.warning("search primary failed (%s), falling back: %s", type(e).__name__, e)
            result = await self._fallback.extract_filter(text, ctx)
            logger.debug("search filter via fallback: %s", result.model_dump(exclude_none=True))
            return result


class FallbackAdviceGenerator:
    def __init__(self, primary: AdviceGenerator, fallback: AdviceGenerator):
        self._primary = primary
        self._fallback = fallback

    async def advise(self, payload: str) -> str:
        try:
            result = await self._primary.advise(payload)
            logger.debug("advice via primary: %d chars", len(result))
            return result
        except (AIRateLimited, AIBadResponse, AIProviderError) as e:
            logger.warning("advice primary failed (%s), falling back: %s", type(e).__name__, e)
            result = await self._fallback.advise(payload)
            logger.debug("advice via fallback: %d chars", len(result))
            return result
