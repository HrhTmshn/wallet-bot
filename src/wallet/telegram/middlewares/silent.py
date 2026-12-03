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
    """Set disable_notification=chat.silent on outgoing send methods.

    Applies only when the caller didn't set disable_notification explicitly, so
    proactive messages (which pass disable_notification=False) always make a
    sound, regardless of silent.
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
