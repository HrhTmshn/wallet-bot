from __future__ import annotations

import groq
from pydantic import ValidationError

from wallet.ai.interfaces import AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited
from wallet.ai.prompts import (
    ADVICE_SYSTEM_PROMPT,
    SEARCH_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    build_search_prompt,
    build_user_prompt,
)
from wallet.ai.schemas import ChatContext, ExtractedIntent, SearchFilter
from wallet.infra.log import get_logger

logger = get_logger("ai.groq")

DEFAULT_MODEL = "openai/gpt-oss-120b"

# gpt-oss is a reasoning model: keep thinking short (token budget) and out of the response.
REASONING = {"reasoning_effort": "low", "include_reasoning": False}


class GroqIntentExtractor:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = groq.AsyncGroq(api_key=api_key)
        self._model = model

    async def extract(self, text: str, ctx: ChatContext) -> ExtractedIntent:
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_user_prompt(text, ctx)},
        ]
        content = await self._chat(messages)
        try:
            return ExtractedIntent.model_validate_json(content)
        except ValidationError as e:
            logger.warning("schema mismatch on first try, retrying with hint: %s", e)
            messages.append({"role": "assistant", "content": content})
            messages.append({
                "role": "user",
                "content": (
                    "Предыдущий ответ не прошёл валидацию. "
                    "Верни СТРОГО валидный JSON по схеме ExtractedIntent, ничего лишнего. "
                    f"Ошибка: {e.errors()[:3]}"
                ),
            })
            retry_content = await self._chat(messages)
            try:
                return ExtractedIntent.model_validate_json(retry_content)
            except ValidationError as e2:
                raise AIBadResponse(f"schema mismatch after retry: {e2}") from e2

    async def _chat(self, messages: list[dict]) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                **REASONING,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0.2,
            )
        except groq.RateLimitError as e:
            raise AIRateLimited(str(e)) from e
        except (groq.APIConnectionError, groq.APITimeoutError) as e:
            raise AIRateLimited(f"transient: {e}") from e
        except (groq.AuthenticationError, groq.PermissionDeniedError, groq.NotFoundError) as e:
            raise AIProviderDown(str(e)) from e
        except groq.APIError as e:
            raise AIProviderError(str(e)) from e

        content = resp.choices[0].message.content if resp.choices else None
        if not content:
            raise AIBadResponse("empty response from groq")
        return content


class GroqSearchFilterExtractor:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = groq.AsyncGroq(api_key=api_key)
        self._model = model

    async def extract_filter(self, text: str, ctx: ChatContext) -> SearchFilter:
        messages = [
            {"role": "system", "content": SEARCH_SYSTEM_PROMPT},
            {"role": "user", "content": build_search_prompt(text, ctx)},
        ]
        content = await self._chat(messages)
        try:
            return SearchFilter.model_validate_json(content)
        except ValidationError as e:
            logger.warning("search schema mismatch, retrying with hint: %s", e)
            messages.append({"role": "assistant", "content": content})
            messages.append({
                "role": "user",
                "content": (
                    "Предыдущий ответ не прошёл валидацию. "
                    "Верни СТРОГО валидный JSON по схеме SearchFilter, ничего лишнего. "
                    f"Ошибка: {e.errors()[:3]}"
                ),
            })
            retry_content = await self._chat(messages)
            try:
                return SearchFilter.model_validate_json(retry_content)
            except ValidationError as e2:
                raise AIBadResponse(f"search schema mismatch after retry: {e2}") from e2

    async def _chat(self, messages: list[dict]) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                **REASONING,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0.1,
            )
        except groq.RateLimitError as e:
            raise AIRateLimited(str(e)) from e
        except (groq.APIConnectionError, groq.APITimeoutError) as e:
            raise AIRateLimited(f"transient: {e}") from e
        except (groq.AuthenticationError, groq.PermissionDeniedError, groq.NotFoundError) as e:
            raise AIProviderDown(str(e)) from e
        except groq.APIError as e:
            raise AIProviderError(str(e)) from e
        content = resp.choices[0].message.content if resp.choices else None
        if not content:
            raise AIBadResponse("empty response from groq")
        return content


class GroqAdviceGenerator:
    """Свободный текст-совет (без json-mode). Один вызов на отчёт, не на сообщение."""

    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = groq.AsyncGroq(api_key=api_key)
        self._model = model

    async def advise(self, payload: str) -> str:
        try:
            resp = await self._client.chat.completions.create(
                model=self._model,
                **REASONING,
                messages=[
                    {"role": "system", "content": ADVICE_SYSTEM_PROMPT},
                    {"role": "user", "content": payload},
                ],
                temperature=0.4,
            )
        except groq.RateLimitError as e:
            raise AIRateLimited(str(e)) from e
        except (groq.APIConnectionError, groq.APITimeoutError) as e:
            raise AIRateLimited(f"transient: {e}") from e
        except (groq.AuthenticationError, groq.PermissionDeniedError, groq.NotFoundError) as e:
            raise AIProviderDown(str(e)) from e
        except groq.APIError as e:
            raise AIProviderError(str(e)) from e
        content = resp.choices[0].message.content if resp.choices else None
        if not content:
            raise AIBadResponse("empty advice from groq")
        return content.strip()
