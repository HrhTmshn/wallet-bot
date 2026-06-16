import sqlite3

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wallet.domain.models import Category, Chat
from wallet.infra.log import get_logger
from wallet.storage import category_repo
from wallet.telegram.format import esc
from wallet.telegram.states import RenameCategory

logger = get_logger("router.categories")

router = Router(name="categories")

_PROTECTED_KINDS = {"saving", "withdrawal"}
_MAX_NAME_LEN = 30

_KIND_LABEL = {
    "income": "Доход",
    "expense": "Расход",
    "saving": "Накопления",
    "withdrawal": "Возврат",
}
_KIND_EMOJI = {
    "income": "💰",
    "expense": "💸",
    "saving": "🐷",
    "withdrawal": "💵",
}


def _get_owned_cat(
    conn: sqlite3.Connection, category_id: int, chat_id: int
) -> Category | None:
    cat = category_repo.get_by_id(conn, category_id)
    if cat is None or cat.chat_id != chat_id:
        return None
    return cat


def _list_markup(conn: sqlite3.Connection, chat_id: int) -> InlineKeyboardMarkup:
    rows = []
    for cat, count in category_repo.list_with_counts(conn, chat_id):
        emoji = _KIND_EMOJI.get(cat.kind, "•")
        rows.append([InlineKeyboardButton(
            text=f"{emoji} {cat.name} ({count})",
            callback_data=f"cat:open:{cat.id}",
        )])
    rows.append([InlineKeyboardButton(text="Закрыть", callback_data="cat:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _card(
    conn: sqlite3.Connection, cat: Category, count: int
) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        f"📂 <b>{esc(cat.name)}</b>",
        f"Тип: {_KIND_LABEL.get(cat.kind, cat.kind)}",
        f"Транзакций: {count}",
    ]
    rows: list[list[InlineKeyboardButton]] = []
    if cat.kind in _PROTECTED_KINDS:
        lines.append("")
        lines.append("Служебная категория — изменять нельзя.")
    else:
        rows.append([InlineKeyboardButton(
            text="✏ Переименовать", callback_data=f"cat:ren:{cat.id}"
        )])
        if count == 0:
            rows.append([InlineKeyboardButton(
                text="🗑 Удалить", callback_data=f"cat:del:{cat.id}"
            )])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="cat:list")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _count_for(conn: sqlite3.Connection, chat_id: int, category_id: int) -> int:
    for cat, count in category_repo.list_with_counts(conn, chat_id):
        if cat.id == category_id:
            return count
    return 0


async def _safe_edit(callback: CallbackQuery, text: str, kb) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


@router.message(Command("categories"))
async def cmd_categories(
    message: Message, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    await message.answer(
        "📂 Категории\n\nНажми на категорию, чтобы переименовать или удалить.",
        reply_markup=_list_markup(conn, chat_record.id),
    )


@router.callback_query(F.data.startswith("cat:"))
async def on_categories(
    callback: CallbackQuery, conn: sqlite3.Connection, chat_record: Chat,
    state: FSMContext,
) -> None:
    parts = (callback.data or "").split(":")
    action = parts[1] if len(parts) >= 2 else ""

    try:
        if action == "list":
            await _safe_edit(
                callback,
                "📂 Категории\n\nНажми на категорию, чтобы переименовать или удалить.",
                _list_markup(conn, chat_record.id),
            )
            await callback.answer()
        elif action == "close":
            await _safe_edit(callback, "Закрыто.", None)
            await callback.answer()
        elif action == "open":
            await _act_open(callback, conn, chat_record, int(parts[2]))
        elif action == "ren":
            await _act_rename_start(callback, conn, chat_record, state, int(parts[2]))
        elif action == "rcancel":
            await state.clear()
            await _act_open(callback, conn, chat_record, int(parts[2]))
        elif action == "del":
            await _act_delete_confirm(callback, conn, chat_record, int(parts[2]))
        elif action == "delok":
            await _act_delete_apply(callback, conn, chat_record, int(parts[2]))
        else:
            await callback.answer()
    except (ValueError, IndexError):
        logger.exception("malformed callback data: %s", callback.data)
        await callback.answer("Ошибка данных кнопки", show_alert=True)


async def _act_open(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, cat_id: int
) -> None:
    cat = _get_owned_cat(conn, cat_id, chat.id)
    if cat is None:
        await _safe_edit(callback, "Категория не найдена.", _list_markup(conn, chat.id))
        await callback.answer()
        return
    text, kb = _card(conn, cat, _count_for(conn, chat.id, cat.id))
    await _safe_edit(callback, text, kb)
    await callback.answer()


async def _act_rename_start(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    state: FSMContext, cat_id: int,
) -> None:
    cat = _get_owned_cat(conn, cat_id, chat.id)
    if cat is None or cat.kind in _PROTECTED_KINDS:
        await callback.answer("Эту категорию изменять нельзя", show_alert=True)
        return
    await state.set_state(RenameCategory.waiting_name)
    prompt_msg = callback.message
    await state.update_data(
        category_id=cat.id,
        prompt_chat_id=prompt_msg.chat.id if prompt_msg else None,
        prompt_message_id=prompt_msg.message_id if prompt_msg else None,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cat:rcancel:{cat.id}")],
    ])
    await _safe_edit(
        callback,
        f"Переименовать «{esc(cat.name)}».\n\n"
        f"Пришли новое имя одним сообщением (до {_MAX_NAME_LEN} символов).",
        kb,
    )
    await callback.answer()


async def _act_delete_confirm(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, cat_id: int
) -> None:
    cat = _get_owned_cat(conn, cat_id, chat.id)
    if cat is None or cat.kind in _PROTECTED_KINDS or _count_for(conn, chat.id, cat.id) != 0:
        await callback.answer("Удалить нельзя", show_alert=True)
        await _act_open(callback, conn, chat, cat_id)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"cat:delok:{cat.id}")],
        [InlineKeyboardButton(text="Отмена", callback_data=f"cat:open:{cat.id}")],
    ])
    await _safe_edit(
        callback,
        f"Удалить категорию «{esc(cat.name)}» навсегда? Транзакций в ней нет.",
        kb,
    )
    await callback.answer()


async def _act_delete_apply(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, cat_id: int
) -> None:
    cat = _get_owned_cat(conn, cat_id, chat.id)
    if cat is None or cat.kind in _PROTECTED_KINDS or _count_for(conn, chat.id, cat.id) != 0:
        await callback.answer("Удалить нельзя", show_alert=True)
        await _safe_edit(callback, "Категория не найдена.", _list_markup(conn, chat.id))
        return
    category_repo.delete(conn, cat.id)
    logger.info("category deleted id=%s chat_db_id=%s name=%s", cat.id, chat.id, cat.name)
    await _safe_edit(
        callback,
        f"Категория «{esc(cat.name)}» удалена.",
        _list_markup(conn, chat.id),
    )
    await callback.answer("Удалено")


@router.message(RenameCategory.waiting_name)
async def on_rename_name(
    message: Message, state: FSMContext, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    raw = (message.text or "").strip()
    if raw.startswith("/"):
        return  # let command handlers (e.g. /cancel) take over
    if not raw:
        await message.answer("Имя не может быть пустым. Пришли название или /cancel.")
        return
    if len(raw) > _MAX_NAME_LEN:
        await message.answer(f"Слишком длинно (макс {_MAX_NAME_LEN}). Попробуй короче.")
        return

    data = await state.get_data()
    cat = _get_owned_cat(conn, data.get("category_id", 0), chat_record.id)
    if cat is None:
        await state.clear()
        await message.answer("Категория не найдена.")
        return

    existing = category_repo.get_by_name(conn, chat_record.id, raw)
    if existing is not None and existing.id != cat.id:
        await message.answer(f"Категория «{esc(raw)}» уже есть. Выбери другое имя.", parse_mode="HTML")
        return

    try:
        category_repo.rename(conn, cat.id, raw)
    except sqlite3.IntegrityError:
        await message.answer(f"Категория «{esc(raw)}» уже есть. Выбери другое имя.", parse_mode="HTML")
        return

    old_name = cat.name
    logger.info("category renamed id=%s chat_db_id=%s %s -> %s", cat.id, chat_record.id, old_name, raw)

    # Update the prompt message in place into the refreshed card (no stale "пришли имя").
    updated = category_repo.get_by_id(conn, cat.id)
    card_text, card_kb = _card(conn, updated, _count_for(conn, chat_record.id, cat.id))
    text = f"✅ «{esc(old_name)}» → «{esc(raw)}»\n\n{card_text}"
    prompt_chat_id = data.get("prompt_chat_id")
    prompt_message_id = data.get("prompt_message_id")
    await state.clear()
    edited = False
    if prompt_chat_id is not None and prompt_message_id is not None and message.bot is not None:
        try:
            await message.bot.edit_message_text(
                text, chat_id=prompt_chat_id, message_id=prompt_message_id,
                reply_markup=card_kb, parse_mode="HTML",
            )
            edited = True
        except Exception:
            edited = False
    if not edited:
        await message.answer(text, reply_markup=card_kb, parse_mode="HTML")
