from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

from wallet.ai.interfaces import AIProviderDown
from wallet.infra.log import get_logger

logger = get_logger("ai.health")

Send = Callable[[str], Awaitable[object]]


class DownAlerts:
    """Tells the admin, at most once a day per service, that an AI service refuses for good."""

    def __init__(self, tz: str, today: Callable[[], date] | None = None):
        self._today = today or (lambda: datetime.now(ZoneInfo(tz)).date())
        self._sent: dict[str, date] = {}
        self._send: Send | None = None

    def bind(self, send: Send) -> None:
        self._send = send

    async def report(self, service: str, err: Exception) -> None:
        logger.error("ai service down: %s: %s", service, err)
        today = self._today()
        if self._send is None or self._sent.get(service) == today:
            return
        self._sent[service] = today
        detail = str(err)
        if len(detail) > 300:
            detail = detail[:300] + "…"
        text = (
            f"⚠️ AI-сервис не работает: {service}\n\n"
            f"Ошибка: {detail}\n\n"
            "Это не временный сбой: модель убрали, ключ не принят или нет доступа. "
            "Если есть запасной сервис, бот работает через него. "
            "Следующее напоминание — не раньше завтра."
        )
        try:
            await self._send(text)
        except Exception:
            logger.exception("failed to send down alert for %s", service)


class Watched:
    """Proxy for an AI provider: reports AIProviderDown to DownAlerts and re-raises it."""

    def __init__(self, inner: object, service: str, alerts: DownAlerts):
        self._inner = inner
        self._service = service
        self._alerts = alerts

    def __getattr__(self, name: str):
        attr = getattr(self._inner, name)
        if not inspect.iscoroutinefunction(attr):
            return attr

        async def call(*args, **kwargs):
            try:
                return await attr(*args, **kwargs)
            except AIProviderDown as e:
                await self._alerts.report(self._service, e)
                raise

        return call
