import asyncio
from types import SimpleNamespace

import pytest

from wallet.ai.interfaces import AIBadResponse
from wallet.ai.whisper_provider import GroqWhisperTranscriber


class _FakeCreate:
    def __init__(self, *, returns=None, raises=None):
        self.returns = returns
        self.raises = raises
        self.last_kwargs: dict | None = None

    async def __call__(self, **kwargs):
        self.last_kwargs = kwargs
        if self.raises is not None:
            raise self.raises
        return self.returns


def _make(returns=None, raises=None) -> tuple[GroqWhisperTranscriber, _FakeCreate]:
    t = GroqWhisperTranscriber(api_key="test")
    fake = _FakeCreate(returns=returns, raises=raises)
    t._client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=fake)))
    return t, fake


def _run(coro):
    return asyncio.run(coro)


def test_transcribe_returns_plain_text():
    t, fake = _make(returns="купил молоко 76")
    out = _run(t.transcribe(b"audio-bytes"))
    assert out == "купил молоко 76"
    assert fake.last_kwargs["model"] == "whisper-large-v3"
    assert fake.last_kwargs["language"] == "ru"
    assert fake.last_kwargs["response_format"] == "text"
    name, data, mime = fake.last_kwargs["file"]
    assert name == "voice.ogg"
    assert data == b"audio-bytes"
    assert mime == "audio/ogg"


def test_transcribe_strips_whitespace():
    t, _ = _make(returns="  купил молоко  \n\n")
    out = _run(t.transcribe(b"x"))
    assert out == "купил молоко"


def test_transcribe_supports_object_response_with_text_attr():
    resp = SimpleNamespace(text="купил хлеб 40")
    t, _ = _make(returns=resp)
    out = _run(t.transcribe(b"x"))
    assert out == "купил хлеб 40"


def test_transcribe_object_without_text_raises_bad_response():
    resp = SimpleNamespace(other="?")
    t, _ = _make(returns=resp)
    with pytest.raises(AIBadResponse):
        _run(t.transcribe(b"x"))


def test_transcribe_passes_custom_lang_hint():
    t, fake = _make(returns="купив хліб")
    _run(t.transcribe(b"x", lang_hint="uk"))
    assert fake.last_kwargs["language"] == "uk"


def test_transcribe_retries_transient_errors(monkeypatch):
    import groq
    import httpx

    from wallet.ai import retry

    waited = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    t = GroqWhisperTranscriber(api_key="test")
    outcomes = [groq.APIConnectionError(request=httpx.Request("POST", "https://api.groq.com/x")), "привет"]

    async def create(**kwargs):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    t._client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
    assert _run(t.transcribe(b"audio")) == "привет"
    assert waited == [3]
