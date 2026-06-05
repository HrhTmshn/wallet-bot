import html
import sqlite3

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import chat_repo, user_repo

logger = get_logger("router.admin")

_STATUS_ICON = {
    "active": "🟢",
    "pending": "🟡",
    "blocked": "🔴",
}


def build_router(admin_id: int) -> Router:
    router = Router(name="admin")
    is_admin = (
        (F.chat.type == "private")
        & (F.chat.id == admin_id)
        & (F.from_user.id == admin_id)
    )

    @router.message(Command("chats"), is_admin)
    async def _chats(message: Message, conn: sqlite3.Connection) -> None:
        chats = chat_repo.list_all(conn)
        if not chats:
            await message.answer("No chats yet.")
            return
        blocks = []
        for c in chats:
            icon = _STATUS_ICON.get(c.status, "⚪")
            name = _chat_display(conn, c)
            blocks.append(
                f"{icon} {name} — {c.status}\n"
                f"   id: <code>{c.telegram_chat_id}</code>, {c.kind}"
            )
        text = f"Known chats ({len(chats)}):\n\n" + "\n\n".join(blocks)
        await message.answer(text, parse_mode="HTML")

    @router.message(Command("block"), is_admin)
    async def _block(
        message: Message, command: CommandObject, conn: sqlite3.Connection
    ) -> None:
        chat_id = _parse_chat_arg(command.args)
        if chat_id is None:
            await message.answer("Usage: /block <chat_id>")
            return
        chat = chat_repo.set_status(conn, chat_id, "blocked")
        if chat is None:
            await message.answer(f"Chat {chat_id} not found.")
            return
        await message.answer(f"Chat #{chat_id} → blocked.")
        logger.info("admin blocked chat_id=%s", chat_id)

    @router.message(Command("unblock"), is_admin)
    async def _unblock(
        message: Message, command: CommandObject, conn: sqlite3.Connection
    ) -> None:
        chat_id = _parse_chat_arg(command.args)
        if chat_id is None:
            await message.answer("Usage: /unblock <chat_id>")
            return
        chat = chat_repo.set_status(conn, chat_id, "active")
        if chat is None:
            await message.answer(f"Chat {chat_id} not found.")
            return
        await message.answer(f"Chat #{chat_id} → active.")
        logger.info("admin unblocked chat_id=%s", chat_id)

    return router


def _chat_display(conn: sqlite3.Connection, chat: Chat) -> str:
    if chat.kind == "private":
        user = user_repo.get(conn, chat.telegram_chat_id)
        if user is not None:
            name_safe = html.escape(user.display())
            return f'<a href="tg://user?id={chat.telegram_chat_id}">{name_safe}</a>'
    return html.escape(chat.title or "(unnamed)")


def _parse_chat_arg(arg: str | None) -> int | None:
    if not arg:
        return None
    try:
        return int(arg.strip())
    except ValueError:
        return None
