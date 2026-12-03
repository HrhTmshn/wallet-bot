import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from wallet.ai.interfaces import AIBadResponse, AIRateLimited
from wallet.ai.receipt_provider import GeminiReceiptParser
from wallet.ai.schemas import CategoryHint, ChatContext


class _FakeGenerate:
    def __init__(self, *, returns=None, raises=None):
        self.returns = returns
        self.raises = raises
        self.last_kwargs: dict | None = None

    async def __call__(self, **kwargs):
        self.last_kwargs = kwargs
        if self.raises is not None:
            raise self.raises
        return self.returns


def _make(returns=None, raises=None) -> tuple[GeminiReceiptParser, _FakeGenerate]:
    p = GeminiReceiptParser(api_key="test")
    fake = _FakeGenerate(returns=returns, raises=raises)
    p._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake)))
    return p, fake


def _run(coro):
    return asyncio.run(coro)


def _ctx() -> ChatContext:
    return ChatContext(
        now_utc=datetime(2026, 6, 8, 12, 0, tzinfo=timezone.utc),
        timezone="Europe/Kyiv",
        currency="UAH",
        categories=[
            CategoryHint(name="Еда", kind="expense"),
            CategoryHint(name="Бытовая химия", kind="expense"),
        ],
    )


def _ok_json(items: list[dict]) -> str:
    return json.dumps({
        "transactions": items,
        "clarification_needed": None,
        "confidence": 0.9,
    })


def test_parse_returns_extracted_intent_with_items():
    payload = _ok_json([
        {
            "kind": "expense", "amount": 76.0, "category_name": "Еда",
            "is_new_category": False, "is_lump_sum": False,
            "occurred_at": None, "note": "молоко",
        },
        {
            "kind": "expense", "amount": 35.0, "category_name": "Бытовая химия",
            "is_new_category": False, "is_lump_sum": False,
            "occurred_at": None, "note": "шампунь",
        },
    ])
    p, fake = _make(returns=SimpleNamespace(text=payload))
    result = _run(p.parse(b"jpeg-bytes", "image/jpeg", _ctx()))
    assert len(result.transactions) == 2
    assert result.transactions[0].note == "молоко"
    assert result.transactions[1].category_name == "Бытовая химия"
    assert result.confidence == 0.9
    assert fake.last_kwargs["model"] == "gemini-2.5-flash"
    contents = fake.last_kwargs["contents"]
    assert isinstance(contents, list)
    assert len(contents) == 2


def test_parse_clarification_when_unreadable():
    payload = json.dumps({
        "transactions": [],
        "clarification_needed": "Чек плохо читается. Переснимите.",
        "confidence": 0.2,
    })
    p, _ = _make(returns=SimpleNamespace(text=payload))
    result = _run(p.parse(b"blurry", "image/jpeg", _ctx()))
    assert result.transactions == []
    assert result.clarification_needed and "плохо читается" in result.clarification_needed


def test_parse_empty_response_raises_bad():
    p, _ = _make(returns=SimpleNamespace(text=""))
    with pytest.raises(AIBadResponse):
        _run(p.parse(b"x", "image/jpeg", _ctx()))


def test_parse_invalid_json_raises_bad():
    p, _ = _make(returns=SimpleNamespace(text="not a json"))
    with pytest.raises(AIBadResponse):
        _run(p.parse(b"x", "image/jpeg", _ctx()))


def test_parse_rate_limit_propagates(monkeypatch):
    from google.genai import errors as genai_errors

    from wallet.ai import retry

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(retry.asyncio, "sleep", no_sleep)

    class FakeClient(genai_errors.ClientError):
        def __init__(self):
            self.code = 429

        def __str__(self):
            return "rate limited"

    p, _ = _make(raises=FakeClient())
    with pytest.raises(AIRateLimited):
        _run(p.parse(b"x", "image/jpeg", _ctx()))
