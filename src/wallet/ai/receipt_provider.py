from __future__ import annotations

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from pydantic import ValidationError

from wallet.ai.interfaces import AIBadResponse, AIProviderError, AIRateLimited
from wallet.ai.prompts import RECEIPT_SYSTEM_PROMPT, build_receipt_user_prompt
from wallet.ai.schemas import ChatContext, ExtractedIntent
from wallet.infra.log import get_logger

logger = get_logger("ai.receipt")

DEFAULT_MODEL = "gemini-2.5-flash"


class GeminiReceiptParser:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        self._client = genai.Client(api_key=api_key)
        self._model = model

    async def parse(
        self, image: bytes, mime: str, ctx: ChatContext
    ) -> ExtractedIntent:
        config = genai_types.GenerateContentConfig(
            system_instruction=RECEIPT_SYSTEM_PROMPT,
            response_mime_type="application/json",
            response_schema=ExtractedIntent,
            temperature=0.2,
        )
        contents = [
            genai_types.Part.from_bytes(data=image, mime_type=mime),
            build_receipt_user_prompt(ctx),
        ]
        try:
            resp = await self._client.aio.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            )
        except genai_errors.ClientError as e:
            if getattr(e, "code", None) == 429:
                raise AIRateLimited(str(e)) from e
            raise AIProviderError(str(e)) from e
        except genai_errors.ServerError as e:
            raise AIRateLimited(f"transient: {e}") from e
        except genai_errors.APIError as e:
            raise AIProviderError(str(e)) from e

        content = resp.text
        if not content:
            raise AIBadResponse("empty response from gemini receipt parser")
        try:
            return ExtractedIntent.model_validate_json(content)
        except ValidationError as e:
            raise AIBadResponse(f"schema mismatch: {e}") from e
