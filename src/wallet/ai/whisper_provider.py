from __future__ import annotations

import groq

from wallet.ai.interfaces import AIBadResponse, AIProviderDown, AIProviderError, AIRateLimited
from wallet.ai.retry import with_retries
from wallet.infra.log import get_logger

logger = get_logger("ai.whisper")

DEFAULT_MODEL = "whisper-large-v3"


class GroqWhisperTranscriber:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL):
        # Our own 3/5/7s schedule replaces the SDK's quick retries.
        self._client = groq.AsyncGroq(api_key=api_key, max_retries=0)
        self._model = model

    async def transcribe(
        self,
        audio: bytes,
        mime: str = "audio/ogg",
        lang_hint: str = "ru",
    ) -> str:
        return await with_retries(lambda: self._transcribe_once(audio, mime, lang_hint), "whisper")

    async def _transcribe_once(self, audio: bytes, mime: str, lang_hint: str) -> str:
        try:
            resp = await self._client.audio.transcriptions.create(
                model=self._model,
                file=("voice.ogg", audio, mime),
                language=lang_hint,
                response_format="text",
                temperature=0.0,
            )
        except groq.RateLimitError as e:
            raise AIRateLimited(str(e)) from e
        except (groq.APIConnectionError, groq.APITimeoutError) as e:
            raise AIRateLimited(f"transient: {e}") from e
        except (groq.AuthenticationError, groq.PermissionDeniedError, groq.NotFoundError) as e:
            raise AIProviderDown(str(e)) from e
        except groq.APIError as e:
            raise AIProviderError(str(e)) from e

        if isinstance(resp, str):
            text = resp
        else:
            text = getattr(resp, "text", None)
            if text is None:
                raise AIBadResponse("no text in whisper response")
        text = text.strip()
        logger.debug(
            "transcribed bytes=%d mime=%s lang=%s -> %r",
            len(audio), mime, lang_hint, text,
        )
        return text
