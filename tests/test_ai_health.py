import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

import groq
import httpx
import pytest
from google.genai import errors as genai_errors

from wallet.ai.gemini_provider import is_gemini_down
from wallet.ai.groq_provider import GroqAdviceGenerator
from wallet.ai.health import DownAlerts, Watched
from wallet.ai.interfaces import AIProviderDown, AIRateLimited


def _run(coro):
    return asyncio.run(coro)


class _Clock:
    def __init__(self):
        self.day = date(2026, 12, 3)

    def __call__(self):
        return self.day


def _alerts():
    clock = _Clock()
    sent: list[str] = []

    async def send(text):
        sent.append(text)

    alerts = DownAlerts("Europe/Kyiv", today=clock)
    alerts.bind(send)
    return alerts, clock, sent


class _Provider:
    def __init__(self, raises):
        self.raises = raises
        self.calls = 0

    async def advise(self, payload):
        self.calls += 1
        if self.raises:
            raise self.raises
        return "ok"


def test_down_alert_once_per_day_per_service():
    alerts, clock, sent = _alerts()
    _run(alerts.report("GROQ", Exception("404")))
    _run(alerts.report("GROQ", Exception("404")))
    _run(alerts.report("Gemini", Exception("403")))
    assert len(sent) == 2
    assert "GROQ" in sent[0] and "Gemini" in sent[1]
    clock.day += timedelta(days=1)
    _run(alerts.report("GROQ", Exception("404")))
    assert len(sent) == 3


def test_watched_reports_down_and_reraises():
    alerts, _, sent = _alerts()
    w = Watched(_Provider(AIProviderDown("model_not_found")), "GROQ", alerts)
    with pytest.raises(AIProviderDown):
        _run(w.advise("x"))
    assert len(sent) == 1 and "model_not_found" in sent[0]


def test_watched_ignores_transient_errors():
    alerts, _, sent = _alerts()
    w = Watched(_Provider(AIRateLimited("503 high demand")), "Gemini", alerts)
    with pytest.raises(AIRateLimited):
        _run(w.advise("x"))
    assert sent == []
    ok = Watched(_Provider(None), "Gemini", alerts)
    assert _run(ok.advise("x")) == "ok"


def _groq_error(cls, status):
    request = httpx.Request("POST", "https://api.groq.com/x")
    return cls("boom", response=httpx.Response(status, request=request), body=None)


@pytest.mark.parametrize("cls,status,expected", [
    (groq.NotFoundError, 404, AIProviderDown),
    (groq.AuthenticationError, 401, AIProviderDown),
    (groq.RateLimitError, 429, AIRateLimited),
])
def test_groq_errors_split_down_vs_transient(cls, status, expected):
    gen = GroqAdviceGenerator(api_key="test")

    async def create(**kwargs):
        raise _groq_error(cls, status)

    gen._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with pytest.raises(expected):
        _run(gen.advise("x"))


def test_groq_requests_new_model_without_reasoning_text():
    gen = GroqAdviceGenerator(api_key="test")
    seen = {}

    async def create(**kwargs):
        seen.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=" совет "))])

    gen._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    assert _run(gen.advise("x")) == "совет"
    assert seen["model"] == "openai/gpt-oss-120b"
    assert seen["include_reasoning"] is False


@pytest.mark.parametrize("code,message,down", [
    (404, "models/gemini-x is not found", True),
    (403, "permission denied", True),
    (400, "API key not valid. Please pass a valid API key.", True),
    (400, "Request contains an invalid argument.", False),
])
def test_gemini_down_classification(code, message, down):
    err = genai_errors.ClientError(code, {"error": {"code": code, "message": message, "status": "X"}})
    assert is_gemini_down(err) is down
