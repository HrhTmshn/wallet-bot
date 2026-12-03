"""Background auto-report scheduler. Lives in the same event loop as polling.
Wakes up once a minute, checks "is it time?" in each chat's timezone, sends the summary
of the closed period, dedups via report_sent_state (survives a restart)."""
from __future__ import annotations

import asyncio
import calendar
import sqlite3
from datetime import datetime

from aiogram import Bot

from wallet.ai.interfaces import AdviceGenerator
from wallet.domain.models import Chat
from wallet.infra import clock
from wallet.infra.log import get_logger
from wallet.storage import chat_repo, report_repo
from wallet.telegram import report_sender

logger = get_logger("scheduler")

_TICK_SECONDS = 60


class ReportScheduler:
    def __init__(
        self, bot: Bot, conn: sqlite3.Connection, advice_generator: AdviceGenerator
    ):
        self._bot = bot
        self._conn = conn
        self._advice = advice_generator
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def _run(self) -> None:
        logger.info("report scheduler started")
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("scheduler tick failed")
            await asyncio.sleep(_TICK_SECONDS)

    async def _tick(self) -> None:
        now = clock.now_utc()
        for chat_id, period, hour, minute in report_repo.all_enabled(self._conn):
            chat = chat_repo.get_by_id(self._conn, chat_id)
            if chat is None or chat.status != "active":
                continue
            last_sent = report_repo.get_last_sent(self._conn, chat_id, period)
            fire, back = _should_fire(chat, period, hour, minute, now, last_sent)
            if not fire:
                continue
            try:
                sent = await report_sender.send_report(
                    self._bot, self._conn, chat, period, back, self._advice
                )
                logger.info("auto-report period=%s chat=%s sent=%s", period, chat_id, sent)
            except Exception:
                logger.exception(
                    "auto-report failed chat=%s period=%s", chat_id, period
                )
            # Always record the attempt (including an empty period / an error) — otherwise
            # the scheduler would retry every minute until the end of the day.
            report_repo.set_last_sent(self._conn, chat_id, period, now)


def _should_fire(
    chat: Chat, period: str, hour: int, minute: int,
    now_utc: datetime, last_sent: datetime | None,
) -> tuple[bool, int]:
    tz = chat.timezone
    now_local = clock.to_local(now_utc, tz)
    if (now_local.hour, now_local.minute) < (hour, minute):
        return (False, 0)
    if last_sent is not None and clock.to_local(last_sent, tz).date() >= now_local.date():
        return (False, 0)  # already sent today
    if period == "day":
        return (True, 0)  # today
    if period == "week":
        return (now_local.weekday() == 0, 1)  # Monday → for the previous week
    if period == "month":
        payday = chat.pay_day or 1
        last_day = calendar.monthrange(now_local.year, now_local.month)[1]
        return (now_local.day == min(payday, last_day), 1)  # payday → for the previous cycle
    return (False, 0)
