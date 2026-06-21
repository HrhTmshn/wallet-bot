import sqlite3

from aiogram import Bot
from aiogram.types import BotCommandScopeChat

from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import command_order_repo
from wallet.telegram import commands

logger = get_logger("telegram.menu")


def effective_order(conn: sqlite3.Connection, chat_id: int, is_admin: bool) -> list[str]:
    custom = command_order_repo.get_order(conn, chat_id)
    return commands.normalize(custom, is_admin) if custom else commands.default_order(is_admin)


async def publish_for_chat(
    bot: Bot | None, conn: sqlite3.Connection, chat: Chat, admin_id: int
) -> None:
    """Publish the chat-scoped slash menu. Only approved chats ever get one —
    that's how command hints stay hidden until the admin approves."""
    if bot is None:
        return
    is_admin = chat.telegram_chat_id == admin_id
    menu = commands.menu_for(effective_order(conn, chat.id, is_admin), is_admin=is_admin)
    try:
        await bot.set_my_commands(
            menu, scope=BotCommandScopeChat(chat_id=chat.telegram_chat_id)
        )
    except Exception as e:
        # Expected for active chats the bot can't reach (user deleted the chat
        # or never started it) — not actionable, so warn without a traceback.
        logger.warning("publish chat menu skipped for %s: %s", chat.telegram_chat_id, e)


async def clear_for_chat(bot: Bot | None, telegram_chat_id: int) -> None:
    if bot is None:
        return
    try:
        await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=telegram_chat_id))
    except Exception as e:
        logger.warning("clear chat menu skipped for %s: %s", telegram_chat_id, e)
