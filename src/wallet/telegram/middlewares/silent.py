import sqlite3
from typing import Any

from aiogram import Bot
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType

from wallet.storage import chat_repo


class SilentSessionMiddleware(BaseRequestMiddleware):
    """Проставляет disable_notification=chat.silent на исходящие send-методы.

    Срабатывает только когда вызывающий не задал disable_notification явно, так
    что проактивные сообщения (передающие disable_notification=False) звучат
    всегда, независимо от silent.
    """

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Any:
        chat_id = getattr(method, "chat_id", None)
        if (
            hasattr(method, "disable_notification")
            and method.disable_notification is None
            and isinstance(chat_id, int)
        ):
            chat = chat_repo.get_by_tg_id(self.conn, chat_id)
            method.disable_notification = bool(
                chat and chat.status == "active" and chat.silent
            )
        return await make_request(bot, method)
