import sqlite3

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    BotCommandScopeChat,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import command_order_repo
from wallet.telegram import commands
from wallet.telegram.states import CommandOrder

logger = get_logger("router.command_order")

router = Router(name="command_order")

_LIST_TEXT = (
    "📋 <b>Порядок команд</b>\n\n"
    "Тап по команде — изменить её место в подсказке, которая всплывает "
    "при наборе / в строке ввода."
)


def _effective_order(conn: sqlite3.Connection, chat_id: int, is_admin: bool) -> list[str]:
    custom = command_order_repo.get_order(conn, chat_id)
    return commands.normalize(custom, is_admin) if custom else commands.default_order(is_admin)


def _list_markup(order: list[str]) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=f"{pos}. /{name} — {commands.DESCRIPTIONS[name]}",
            callback_data=f"cmd:open:{name}",
        )]
        for pos, name in enumerate(order, start=1)
    ]
    rows.append([InlineKeyboardButton(text="↩ Сбросить", callback_data="cmd:reset")])
    rows.append([InlineKeyboardButton(text="Закрыть", callback_data="cmd:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _card(order: list[str], name: str) -> tuple[str, InlineKeyboardMarkup]:
    pos = order.index(name) + 1
    total = len(order)
    text = (
        f"<b>/{name}</b> — {commands.DESCRIPTIONS[name]}\n\n"
        f"Сейчас номер: {pos} из {total}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⬆ Выше", callback_data=f"cmd:up:{name}"),
            InlineKeyboardButton(text="⬇ Ниже", callback_data=f"cmd:down:{name}"),
        ],
        [InlineKeyboardButton(text="✏ Задать номер", callback_data=f"cmd:setn:{name}")],
        [InlineKeyboardButton(text="← К списку", callback_data="cmd:list")],
    ])
    return text, kb


async def _safe_edit(callback: CallbackQuery, text: str, kb) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


async def _publish(bot: Bot | None, chat: Chat, admin_id: int, order: list[str]) -> None:
    # Push the chat-scoped slash menu reflecting this chat's custom order.
    if bot is None:
        return
    menu = commands.menu_for(order, is_admin=chat.telegram_chat_id == admin_id)
    try:
        await bot.set_my_commands(
            menu, scope=BotCommandScopeChat(chat_id=chat.telegram_chat_id)
        )
    except Exception:
        logger.exception("set_my_commands (chat scope) failed")


async def _reset_menu(bot: Bot | None, chat: Chat, admin_id: int) -> None:
    if bot is None:
        return
    try:
        if chat.telegram_chat_id == admin_id:
            # Admin keeps a chat-scoped menu (default order, incl. admin commands).
            await bot.set_my_commands(
                commands.admin_menu(),
                scope=BotCommandScopeChat(chat_id=chat.telegram_chat_id),
            )
        else:
            # Drop the override → fall back to the global default-scope menu.
            await bot.delete_my_commands(
                scope=BotCommandScopeChat(chat_id=chat.telegram_chat_id)
            )
    except Exception:
        logger.exception("reset chat menu failed")


@router.message(Command("commands"))
async def cmd_commands(
    message: Message, conn: sqlite3.Connection, chat_record: Chat, admin_id: int
) -> None:
    is_admin = chat_record.telegram_chat_id == admin_id
    order = _effective_order(conn, chat_record.id, is_admin)
    await message.answer(_LIST_TEXT, reply_markup=_list_markup(order), parse_mode="HTML")
    logger.info("/commands chat_id=%s", message.chat.id)


@router.callback_query(F.data.startswith("cmd:"))
async def on_command_order(
    callback: CallbackQuery, conn: sqlite3.Connection, chat_record: Chat,
    state: FSMContext, admin_id: int,
) -> None:
    parts = (callback.data or "").split(":")
    action = parts[1] if len(parts) >= 2 else ""
    name = parts[2] if len(parts) >= 3 else ""
    is_admin = chat_record.telegram_chat_id == admin_id

    try:
        if action == "list":
            await _show_list(callback, conn, chat_record, is_admin)
        elif action == "open":
            await _show_card(callback, conn, chat_record, is_admin, name)
        elif action in ("up", "down"):
            await _move(callback, conn, chat_record, admin_id, is_admin, name, action)
        elif action == "setn":
            await _ask_number(callback, conn, chat_record, is_admin, state, name)
        elif action == "cancel":
            await state.clear()
            await _show_card(callback, conn, chat_record, is_admin, name)
        elif action == "reset":
            await _reset_confirm(callback)
        elif action == "resetok":
            await _reset_apply(callback, conn, chat_record, admin_id, is_admin)
        elif action == "close":
            await _safe_edit(callback, "Закрыто. Открыть снова — /commands.", None)
            await callback.answer()
        else:
            await callback.answer()
    except (ValueError, IndexError):
        logger.exception("malformed command_order callback: %s", callback.data)
        await callback.answer("Ошибка данных кнопки", show_alert=True)


async def _show_list(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, is_admin: bool
) -> None:
    order = _effective_order(conn, chat.id, is_admin)
    await _safe_edit(callback, _LIST_TEXT, _list_markup(order))
    await callback.answer()


async def _show_card(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    is_admin: bool, name: str,
) -> None:
    order = _effective_order(conn, chat.id, is_admin)
    if name not in order:
        await _show_list(callback, conn, chat, is_admin)
        return
    text, kb = _card(order, name)
    await _safe_edit(callback, text, kb)
    await callback.answer()


async def _move(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    admin_id: int, is_admin: bool, name: str, action: str,
) -> None:
    order = _effective_order(conn, chat.id, is_admin)
    if name not in order:
        await _show_list(callback, conn, chat, is_admin)
        return
    new_order = (
        commands.move_up(order, name, is_admin)
        if action == "up"
        else commands.move_down(order, name, is_admin)
    )
    command_order_repo.save_order(conn, chat.id, new_order)
    await _publish(callback.message.bot if callback.message else None, chat, admin_id, new_order)
    logger.info("command_order %s %s chat_db_id=%s", action, name, chat.id)
    text, kb = _card(new_order, name)
    await _safe_edit(callback, text, kb)
    await callback.answer()


async def _ask_number(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    is_admin: bool, state: FSMContext, name: str,
) -> None:
    order = _effective_order(conn, chat.id, is_admin)
    if name not in order:
        await _show_list(callback, conn, chat, is_admin)
        return
    await state.set_state(CommandOrder.waiting_number)
    panel = callback.message
    await state.update_data(
        cmd_name=name,
        panel_chat_id=panel.chat.id if panel else None,
        panel_message_id=panel.message_id if panel else None,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cmd:cancel:{name}")],
    ])
    await _safe_edit(
        callback,
        f"<b>/{name}</b> — пришли номер ответом (целое число).\n"
        f"1 — первая в списке, бо́льшие — ниже. Из {len(order)} команд.",
        kb,
    )
    await callback.answer()


async def _reset_confirm(callback: CallbackQuery) -> None:
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩ Да, сбросить", callback_data="cmd:resetok")],
        [InlineKeyboardButton(text="Отмена", callback_data="cmd:list")],
    ])
    await _safe_edit(callback, "Сбросить порядок команд к стандартному?", kb)
    await callback.answer()


async def _reset_apply(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    admin_id: int, is_admin: bool,
) -> None:
    command_order_repo.clear(conn, chat.id)
    await _reset_menu(callback.message.bot if callback.message else None, chat, admin_id)
    logger.info("command_order reset chat_db_id=%s", chat.id)
    await _show_list(callback, conn, chat, is_admin)


@router.message(CommandOrder.waiting_number)
async def on_number(
    message: Message, state: FSMContext, conn: sqlite3.Connection,
    chat_record: Chat, admin_id: int,
) -> None:
    raw = (message.text or "").strip()
    if raw.startswith("/"):
        return  # let command handlers take over

    is_admin = chat_record.telegram_chat_id == admin_id
    data = await state.get_data()
    name = data.get("cmd_name")
    order = _effective_order(conn, chat_record.id, is_admin)
    if name not in order:
        await state.clear()
        return

    try:
        rank = int(raw)
    except ValueError:
        await message.answer("Нужно целое число, например 1. Или нажми Отмена.")
        return  # keep state for another try

    new_order = commands.set_rank(order, name, rank, is_admin)
    command_order_repo.save_order(conn, chat_record.id, new_order)
    await _publish(message.bot, chat_record, admin_id, new_order)
    logger.info("command_order set %s -> %s chat_db_id=%s", name, rank, chat_record.id)

    panel_chat_id = data.get("panel_chat_id")
    panel_message_id = data.get("panel_message_id")
    await state.clear()
    text, kb = _card(new_order, name)
    edited = False
    if panel_chat_id is not None and panel_message_id is not None and message.bot is not None:
        try:
            await message.bot.edit_message_text(
                text, chat_id=panel_chat_id, message_id=panel_message_id,
                reply_markup=kb, parse_mode="HTML",
            )
            edited = True
        except Exception:
            edited = False
    if not edited:
        await message.answer(text, reply_markup=kb, parse_mode="HTML")
