import html
import sqlite3

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import chat_repo, user_repo
from wallet.telegram import menu
from wallet.telegram.routers.common import START_TEXT, HELP_TEXT

logger = get_logger("router.admin")

_STATUS_ICON = {
    "active": "🟢",
    "pending": "🟡",
    "blocked": "🔴",
}


_ADMIN_EXTRA = (
    "\n\n<b>— Команды админа —</b>\n"
    "/chats — список всех чатов со статусами и tg-id\n"
    "/block <code>&lt;chat_id&gt;</code> — заблокировать чат "
    "(статус blocked, бот молчит)\n"
    "/unblock <code>&lt;chat_id&gt;</code> — снять блокировку\n"
    "/forget <code>&lt;chat_id&gt;</code> — стереть чат из БД полностью "
    "(категории и транзакции тоже). При следующем сообщении пройдёт регистрацию заново.\n\n"
    "Уведомления о новом пользователе (запрос доступа) приходят со звуком всегда, "
    "даже если в твоём чате включён /silent."
)


def build_router(admin_id: int) -> Router:
    router = Router(name="admin")
    is_admin = (
        (F.chat.type == "private")
        & (F.chat.id == admin_id)
        & (F.from_user.id == admin_id)
    )

    @router.message(Command("start"), is_admin)
    async def _admin_start(message: Message) -> None:
        await message.answer(START_TEXT + _ADMIN_EXTRA, parse_mode="HTML")
        logger.info("/start (admin) chat_id=%s", message.chat.id)

    @router.message(Command("help"), is_admin)
    async def _admin_help(message: Message) -> None:
        await message.answer(HELP_TEXT + _ADMIN_EXTRA, parse_mode="HTML")
        logger.info("/help (admin) chat_id=%s", message.chat.id)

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
        if chat_id == admin_id:
            await message.answer("Нельзя заблокировать свой собственный админ-чат.")
            return
        chat = chat_repo.set_status(conn, chat_id, "blocked")
        if chat is None:
            await message.answer(f"Chat {chat_id} not found.")
            return
        await menu.clear_for_chat(message.bot, chat_id)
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
        await menu.publish_for_chat(message.bot, conn, chat, admin_id)
        await message.answer(f"Chat #{chat_id} → active.")
        logger.info("admin unblocked chat_id=%s", chat_id)

    @router.message(Command("forget"), is_admin)
    async def _forget(
        message: Message, command: CommandObject, conn: sqlite3.Connection
    ) -> None:
        chat_id = _parse_chat_arg(command.args)
        if chat_id is None:
            await message.answer("Usage: /forget <chat_id>")
            return
        if chat_id == admin_id:
            await message.answer("Нельзя забыть свой собственный админ-чат.")
            return
        deleted = chat_repo.delete_by_tg_id(conn, chat_id)
        if not deleted:
            await message.answer(f"Chat {chat_id} not found.")
            return
        await menu.clear_for_chat(message.bot, chat_id)
        await message.answer(
            f"Chat #{chat_id} забыт. При следующем сообщении пройдёт регистрацию заново."
        )
        logger.info("admin forgot chat_id=%s", chat_id)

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
