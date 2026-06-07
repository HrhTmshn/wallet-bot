import sqlite3
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, Bot
from aiogram.types import Chat as TgChat
from aiogram.types import TelegramObject, Update
from aiogram.types import User as TgUser

from wallet.infra.log import get_logger
from wallet.services import auth_service
from wallet.storage import chat_repo, seed, user_repo

logger = get_logger("middleware.auth")


class AuthMiddleware(BaseMiddleware):
    def __init__(self, conn: sqlite3.Connection, admin_id: int):
        self.conn = conn
        self.admin_id = admin_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_chat, tg_user = self._extract(event)
        if tg_chat is None:
            # inline queries / chosen_inline / etc — out of scope for MVP
            return None

        if tg_user is not None:
            user_repo.upsert(
                self.conn,
                tg_user.id,
                tg_user.username,
                tg_user.first_name,
                tg_user.last_name,
            )

        chat = chat_repo.get_by_tg_id(self.conn, tg_chat.id)

        is_admin_private = (
            tg_user is not None
            and tg_user.id == self.admin_id
            and tg_chat.type == "private"
            and tg_chat.id == self.admin_id
        )

        if chat is None and is_admin_private:
            chat = chat_repo.ensure_admin_chat(
                self.conn, tg_chat.id, _title_for(tg_chat, tg_user)
            )
            inserted = seed.seed_categories_for_chat(self.conn, chat.id)
            logger.info(
                "admin chat bootstrapped tg_chat_id=%s, seeded %d categories",
                tg_chat.id, inserted,
            )
        elif is_admin_private and chat is not None and chat.status != "active":
            logger.warning(
                "admin chat tg_chat_id=%s had status=%s — force-restoring to active",
                tg_chat.id, chat.status,
            )
            chat = chat_repo.ensure_admin_chat(
                self.conn, tg_chat.id, _title_for(tg_chat, tg_user)
            )

        if chat is None:
            chat = chat_repo.create_pending(
                self.conn, tg_chat.id, tg_chat.type, _title_for(tg_chat, tg_user)
            )
            logger.info(
                "new chat pending tg_chat_id=%s kind=%s requested_by=%s",
                tg_chat.id, tg_chat.type,
                tg_user.id if tg_user else None,
            )
            await self._notify_chat_restricted(event, data)
            await self._notify_admin_new_request(data, chat, tg_user)
            return None

        chat_repo.update_title(self.conn, tg_chat.id, _title_for(tg_chat, tg_user))

        if chat.status == "active":
            data["chat_record"] = chat
            return await handler(event, data)

        if chat.status == "pending":
            logger.debug("ignoring update from pending chat tg_chat_id=%s", tg_chat.id)
            return None

        if chat.status == "blocked":
            logger.debug("ignoring update from blocked chat tg_chat_id=%s", tg_chat.id)
            return None

        logger.warning("unknown chat status %r for tg_chat_id=%s — passing through", chat.status, tg_chat.id)
        return await handler(event, data)

    @staticmethod
    def _extract(event: TelegramObject) -> tuple[TgChat | None, TgUser | None]:
        if isinstance(event, Update):
            if event.message:
                return event.message.chat, event.message.from_user
            if event.edited_message:
                return event.edited_message.chat, event.edited_message.from_user
            if event.callback_query and event.callback_query.message:
                return event.callback_query.message.chat, event.callback_query.from_user
        return None, None

    async def _notify_chat_restricted(self, event: TelegramObject, data: dict[str, Any]) -> None:
        if not isinstance(event, Update) or event.message is None:
            return
        try:
            await event.message.answer(
                "Доступ ограничен. Запрос отправлен администратору, дождись подтверждения."
            )
        except Exception:
            logger.exception("failed to send 'access restricted' reply")

    async def _notify_admin_new_request(
        self, data: dict[str, Any], chat, tg_user: TgUser | None
    ) -> None:
        bot: Bot | None = data.get("bot")
        if bot is None:
            logger.warning("bot not in middleware data; cannot DM admin")
            return
        await auth_service.dm_admin_request(bot, self.admin_id, chat, tg_user)


def _title_for(tg_chat: TgChat, tg_user: TgUser | None) -> str | None:
    if tg_chat.type == "private":
        if tg_user is not None:
            return _display_name(tg_user)
        return tg_chat.first_name or tg_chat.username
    return tg_chat.title


def _display_name(tg_user: TgUser) -> str:
    if tg_user.username:
        return f"@{tg_user.username}"
    name = " ".join(p for p in (tg_user.first_name, tg_user.last_name) if p)
    return name or f"id:{tg_user.id}"
