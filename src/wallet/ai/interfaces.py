from typing import Protocol

from wallet.ai.schemas import ChatContext, ExtractedIntent, SearchFilter


class IntentExtractor(Protocol):
    async def extract(self, text: str, ctx: ChatContext) -> ExtractedIntent: ...


class SearchFilterExtractor(Protocol):
    async def extract_filter(self, text: str, ctx: ChatContext) -> SearchFilter: ...


class TranscriptionProvider(Protocol):
    async def transcribe(self, audio: bytes, mime: str, lang_hint: str = "ru") -> str: ...


class ReceiptParser(Protocol):
    async def parse(self, image: bytes, mime: str, ctx: ChatContext) -> ExtractedIntent: ...


class AdviceGenerator(Protocol):
    async def advise(self, payload: str) -> str: ...


class AIProviderError(Exception):
    pass


class AIRateLimited(AIProviderError):
    pass


class AIBadResponse(AIProviderError):
    pass


class AIProviderDown(AIProviderError):
    """The service refuses for good: model removed, bad key, no access. Not a transient blip."""
