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

from wallet.domain.budget import check_today_spend
from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import category_repo, transaction_repo
from wallet.telegram.states import AddTransaction

logger = get_logger("router.transactions")

router = Router(name="transactions")

_KIND_LABELS = {
    "income": "💰 Доход",
    "expense": "💸 Расход",
    "saving": "🐷 Накопление",
}

_CANCEL_BUTTON = [InlineKeyboardButton(text="❌ Отмена", callback_data="addno")]


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    if await state.get_state() is None:
        await message.answer("Нет активного диалога.")
        return
    await state.clear()
    await message.answer("Отменено.")


@router.message(Command("add"))
async def cmd_add(
    message: Message, state: FSMContext, chat_record: Chat
) -> None:
    await state.clear()
    await state.set_state(AddTransaction.waiting_kind)
    await state.update_data(
        chat_db_id=chat_record.id,
        currency=chat_record.currency,
    )
    rows = [
        [InlineKeyboardButton(text=label, callback_data=f"addk:{kind}")]
        for kind, label in _KIND_LABELS.items()
    ]
    rows.append(_CANCEL_BUTTON)
    await message.answer(
        "Что записываем?",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(AddTransaction.waiting_kind, F.data.startswith("addk:"))
async def on_kind_picked(
    callback: CallbackQuery, state: FSMContext, conn: sqlite3.Connection
) -> None:
    kind = (callback.data or "").split(":", 1)[1]
    if kind not in _KIND_LABELS:
        await callback.answer("Invalid kind", show_alert=True)
        return

    data = await state.get_data()
    cats = category_repo.list_for_chat(conn, data["chat_db_id"], kind=kind)
    if not cats:
        if callback.message is not None:
            await callback.message.edit_text(
                f"Нет категорий для «{_KIND_LABELS[kind]}». Добавим позже.",
                reply_markup=None,
            )
        await state.clear()
        await callback.answer()
        return

    await state.update_data(kind=kind)
    await state.set_state(AddTransaction.waiting_category)

    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for cat in cats:
        row.append(InlineKeyboardButton(text=cat.name, callback_data=f"addc:{cat.id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(_CANCEL_BUTTON)

    if callback.message is not None:
        await callback.message.edit_text(
            f"{_KIND_LABELS[kind]} — выбери категорию:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
    await callback.answer()


@router.callback_query(AddTransaction.waiting_category, F.data.startswith("addc:"))
async def on_category_picked(
    callback: CallbackQuery, state: FSMContext, conn: sqlite3.Connection
) -> None:
    try:
        category_id = int((callback.data or "").split(":", 1)[1])
    except ValueError:
        await callback.answer("Invalid category id", show_alert=True)
        return

    cat = category_repo.get_by_id(conn, category_id)
    if cat is None:
        await callback.answer("Категория не найдена", show_alert=True)
        return

    data = await state.get_data()
    await state.update_data(category_id=cat.id, category_name=cat.name)
    await state.set_state(AddTransaction.waiting_amount)

    if callback.message is not None:
        await callback.message.edit_text(
            f"{_KIND_LABELS[data['kind']]} → {cat.name}\n\n"
            f"Введи сумму (например: 76 или 76.50).",
            reply_markup=None,
        )
    await callback.answer()


@router.message(AddTransaction.waiting_amount, F.text)
async def on_amount_entered(
    message: Message,
    state: FSMContext,
    chat_record: Chat,
    conn: sqlite3.Connection,
) -> None:
    raw = (message.text or "").strip()
    if raw.startswith("/"):
        return  # let other routers handle commands
    raw_normalized = raw.replace(",", ".")
    try:
        amount = float(raw_normalized)
    except ValueError:
        await message.answer("Не похоже на число. Попробуй ещё раз или /cancel.")
        return
    if amount <= 0:
        await message.answer("Сумма должна быть больше нуля.")
        return

    data = await state.get_data()
    await state.update_data(amount=amount)
    await state.set_state(AddTransaction.waiting_confirm)

    preview_lines = [
        "Подтверди:",
        "",
        _KIND_LABELS[data["kind"]],
        f"Категория: {data['category_name']}",
        f"Сумма: {amount:.2f} {chat_record.currency}",
    ]
    if data["kind"] == "expense":
        check = check_today_spend(
            conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
            new_amount=amount,
        )
        if check.over:
            preview_lines.append("")
            preview_lines.append(
                f"⚠ Сегодня уже потрачено {check.today_spent:.2f} {chat_record.currency}. "
                f"После операции будет {check.today_after:.2f}, "
                f"таргет {check.target_day:.2f}. Превышение: +{check.by:.2f}."
            )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Сохранить", callback_data="addok")],
        _CANCEL_BUTTON,
    ])
    await message.answer("\n".join(preview_lines), reply_markup=kb)


@router.callback_query(AddTransaction.waiting_confirm, F.data == "addok")
async def on_confirm(
    callback: CallbackQuery, state: FSMContext, conn: sqlite3.Connection
) -> None:
    data = await state.get_data()
    tx = transaction_repo.create(
        conn,
        chat_id=data["chat_db_id"],
        category_id=data["category_id"],
        amount=data["amount"],
        kind=data["kind"],
        source="manual",
        added_by_tg_user_id=callback.from_user.id if callback.from_user else None,
    )
    await state.clear()
    if callback.message is not None:
        await callback.message.edit_text(
            f"✅ Записано (id={tx.id})\n\n"
            f"{_KIND_LABELS[tx.kind]} · {data['category_name']} · "
            f"{tx.amount:.2f} {data['currency']}",
            reply_markup=None,
        )
    await callback.answer("Записано")
    logger.info(
        "tx created id=%s chat_db_id=%s kind=%s amount=%s category=%s",
        tx.id, data["chat_db_id"], tx.kind, tx.amount, data["category_name"],
    )


@router.callback_query(F.data == "addno")
async def on_cancel_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        try:
            await callback.message.edit_text("Отменено.", reply_markup=None)
        except Exception:
            pass
    await callback.answer("Отменено")
