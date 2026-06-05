import asyncio
from datetime import datetime, timezone

import pytest

from wallet.ai.interfaces import AIBadResponse, AIProviderError, AIRateLimited
from wallet.ai.router import FallbackIntentExtractor
from wallet.ai.schemas import ChatContext, ExtractedIntent, ParsedTransaction


def _ctx() -> ChatContext:
    return ChatContext(
        now_utc=datetime(2026, 6, 5, 12, 0, tzinfo=timezone.utc),
        timezone="Europe/Kyiv",
        currency="UAH",
        categories=[],
    )


class _Stub:
    def __init__(self, intent: ExtractedIntent):
        self.intent = intent
        self.calls = 0

    async def extract(self, text, ctx):
        self.calls += 1
        return self.intent


class _Failing:
    def __init__(self, exc: Exception):
        self.exc = exc
        self.calls = 0

    async def extract(self, text, ctx):
        self.calls += 1
        raise self.exc


def _run(coro):
    return asyncio.run(coro)


def test_primary_succeeds_fallback_not_called():
    primary = _Stub(ExtractedIntent(transactions=[], confidence=0.9))
    fallback = _Stub(ExtractedIntent(transactions=[], confidence=0.0))
    r = FallbackIntentExtractor(primary, fallback)
    out = _run(r.extract("x", _ctx()))
    assert out.confidence == 0.9
    assert primary.calls == 1
    assert fallback.calls == 0


def test_fallback_on_rate_limited():
    primary = _Failing(AIRateLimited("429"))
    fallback = _Stub(ExtractedIntent(transactions=[], confidence=0.5))
    r = FallbackIntentExtractor(primary, fallback)
    out = _run(r.extract("x", _ctx()))
    assert out.confidence == 0.5
    assert primary.calls == 1
    assert fallback.calls == 1


def test_fallback_on_bad_response():
    primary = _Failing(AIBadResponse("schema mismatch"))
    fallback = _Stub(ExtractedIntent(transactions=[], confidence=0.5))
    r = FallbackIntentExtractor(primary, fallback)
    out = _run(r.extract("x", _ctx()))
    assert out.confidence == 0.5
    assert fallback.calls == 1


def test_fallback_on_provider_error():
    primary = _Failing(AIProviderError("oops"))
    fallback = _Stub(ExtractedIntent(transactions=[], confidence=0.5))
    r = FallbackIntentExtractor(primary, fallback)
    out = _run(r.extract("x", _ctx()))
    assert fallback.calls == 1


def test_both_fail_bubbles_up():
    primary = _Failing(AIRateLimited("429 a"))
    fallback = _Failing(AIRateLimited("429 b"))
    r = FallbackIntentExtractor(primary, fallback)
    with pytest.raises(AIRateLimited):
        _run(r.extract("x", _ctx()))


def test_parsed_transaction_requires_aware_datetime():
    with pytest.raises(Exception):
        ParsedTransaction.model_validate({
            "kind": "expense",
            "amount": 50,
            "category_name": "Еда",
            "occurred_at": "2026-06-04T18:00:00",  # naive — must reject
        })


def test_parsed_transaction_converts_to_utc():
    t = ParsedTransaction.model_validate({
        "kind": "expense",
        "amount": 50,
        "category_name": "Еда",
        "occurred_at": "2026-06-04T18:00:00+02:00",
    })
    assert t.occurred_at is not None
    assert t.occurred_at.tzinfo == timezone.utc
    assert t.occurred_at.hour == 16


def test_extracted_intent_parses_full_payload():
    payload = {
        "transactions": [
            {
                "kind": "expense",
                "amount": 76,
                "category_name": "Еда",
                "is_new_category": False,
                "occurred_at": None,
                "note": "молоко",
            }
        ],
        "clarification_needed": None,
        "confidence": 0.95,
    }
    intent = ExtractedIntent.model_validate(payload)
    assert intent.confidence == 0.95
    assert len(intent.transactions) == 1
    assert intent.transactions[0].note == "молоко"
