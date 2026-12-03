from __future__ import annotations

import asyncio

import aiohttp
import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from wallet.ai.interfaces import AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited
from wallet.ai.prompts import (
    ADVICE_SYSTEM_PROMPT,
    SEARCH_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_search_prompt,
    build_user_prompt,
)
from wallet.ai.retry import with_retries
from wallet.ai.schemas import ChatContext, ExtractedIntent, SearchFilter
from wallet.infra.log import get_logger

logger = get_logger("ai.gemini")

DEFAULT_MODEL = "gemini-2.5-flash"


def is_gemini_down(e: genai_errors.ClientError) -> bool:
    code = getattr(e, "code", None)
    # A revoked/invalid key comes back as 400 INVALID_ARGUMENT, not 401.
    return code in (401, 403, 404) or (code == 400 and "API key" in str(e))


async def _generate_once(client: genai.Client, model: str, contents, config):
    try:
        return await client.aio.models.generate_content(model=model, contents=contents, config=config)
    except genai_errors.ClientError as e:
        if getattr(e, "code", None) == 429:
            raise AIRateLimited(str(e)) from e
        if is_gemini_down(e):
            raise AIProviderDown(str(e)) from e
        raise AIProviderError(str(e)) from e
    except genai_errors.ServerError as e:
        raise AIRateLimited(f"transient: {e}") from e
    except genai_errors.APIError as e:
        raise AIProviderError(str(e)) from e
    except (aiohttp.ClientError, httpx.TransportError, asyncio.TimeoutError) as e:
        raise AIRateLimited(f"transient: {e!r}") from e


async def generate(client: genai.Client, model: str, contents, config):
    return await with_retries(lambda: _generate_once(client, model, contents, config), "gemini")


class GeminiIntentExtractor:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def extract(self, text: str, ctx: ChatContext) -> ExtractedIntent:
        config = genai_types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=ExtractedIntent,
            temperature=0.2,
        )
        resp = await generate(self._client, self._model, build_user_prompt(text, ctx), config)

        content = resp.text
        if not content:
            raise AIBadResponse("empty response from gemini")
        try:
            return ExtractedIntent.model_validate_json(content)
        except ValidationError as e:
            raise AIBadResponse(f"schema mismatch: {e}") from e


class GeminiSearchFilterExtractor:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def extract_filter(self, text: str, ctx: ChatContext) -> SearchFilter:
        config = genai_types.GenerateContentConfig(
            system_instruction=SEARCH_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=SearchFilter,
            temperature=0.1,
        )
        resp = await generate(self._client, self._model, build_search_prompt(text, ctx), config)

        content = resp.text
        if not content:
            raise AIBadResponse("empty response from gemini")
        try:
            return SearchFilter.model_validate_json(content)
        except ValidationError as e:
            raise AIBadResponse(f"search schema mismatch: {e}") from e


class GeminiAdviceGenerator:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def advise(self, payload: str) -> str:
        config = genai_types.GenerateContentConfig(
            system_instruction=ADVICE_SYSTEM_PROMPT,
            temperature=0.4,
        )
        resp = await generate(self._client, self._model, payload, config)
        content = resp.text
        if not content:
            raise AIBadResponse("empty advice from gemini")
        return content.strip()
