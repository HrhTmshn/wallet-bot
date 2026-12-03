import asyncio
from types import SimpleNamespace

import aiohttp
import pytest
from google.genai import errors as genai_errors

from wallet.ai import retry
from wallet.ai.gemini_provider import GeminiAdviceGenerator
from wallet.ai.interfaces import AIProviderDown, AIRateLimited


def _overloaded():
    return genai_errors.ServerError(503, {"error": {"code": 503, "message": "high demand", "status": "UNAVAILABLE"}})


def _not_found():
    return genai_errors.ClientError(404, {"error": {"code": 404, "message": "model not found", "status": "NOT_FOUND"}})


@pytest.fixture
def sleeps(monkeypatch):
    waited: list[float] = []

    async def fake_sleep(seconds):
        waited.append(seconds)

    monkeypatch.setattr(retry.asyncio, "sleep", fake_sleep)
    return waited


def _advisor(outcomes):
    gen = GeminiAdviceGenerator(api_key="test")
    calls = []

    async def generate_content(**kwargs):
        calls.append(kwargs)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(text=outcome)

    gen._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=generate_content)))
    return gen, calls


def test_retries_transient_then_succeeds(sleeps):
    gen, calls = _advisor([_overloaded(), aiohttp.ClientConnectionError("dns"), "совет"])
    assert asyncio.run(gen.advise("x")) == "совет"
    assert len(calls) == 3
    assert sleeps == [3, 5]


def test_gives_up_after_three_retries(sleeps):
    gen, calls = _advisor([_overloaded()] * 4)
    with pytest.raises(AIRateLimited):
        asyncio.run(gen.advise("x"))
    assert len(calls) == 4
    assert sleeps == [3, 5, 7]


def test_hard_failure_not_retried(sleeps):
    gen, calls = _advisor([_not_found()])
    with pytest.raises(AIProviderDown):
        asyncio.run(gen.advise("x"))
    assert len(calls) == 1
    assert sleeps == []
