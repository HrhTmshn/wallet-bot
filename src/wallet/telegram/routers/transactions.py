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

from wallet.domain.budget import (
    ConservationCheck,
    check_conservation,
    check_today_spend,
)
from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import category_repo, transaction_repo
from wallet.storage.seed import ensure_withdrawal_category
from wallet.telegram.format import esc, hide_money
from wallet.telegram.states import AddTransaction

logger = get_logger("router.transactions")

router = Router(name="transactions")

_KIND_LABELS = {
    "income": "💰 Доход",
    "expense": "💸 Расход",
    "saving": "🐷 Накопление",
    "withdrawal": "💵 Возврат",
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
    logger.debug("fsm /add start chat=%s -> waiting_kind", chat_record.id)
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

    if kind == "withdrawal":
        cat = ensure_withdrawal_category(conn, data["chat_db_id"])
        await state.update_data(
            kind=kind, category_id=cat.id, category_name=cat.name
        )
        await state.set_state(AddTransaction.waiting_amount)
        logger.debug("fsm kind=%s chat=%s -> waiting_amount", kind, data["chat_db_id"])
        if callback.message is not None:
            await callback.message.edit_text(
                f"{_KIND_LABELS[kind]} → {cat.name}\n\n"
                f"Введи сумму (например: 5000 или 5000.50).",
                reply_markup=None,
            )
        await callback.answer()
        return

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
    logger.debug("fsm kind=%s chat=%s -> waiting_category", kind, data["chat_db_id"])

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
    logger.debug("fsm category=%s chat=%s -> waiting_amount", cat.name, data["chat_db_id"])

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
    await state.update_data(amount=amount, is_lump_sum=False)
    await state.set_state(AddTransaction.waiting_confirm)
    logger.debug("fsm amount=%s chat=%s -> waiting_confirm", amount, data["chat_db_id"])

    text, kb = _render_add_confirm(data, amount, False, chat_record, conn)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(AddTransaction.waiting_confirm, F.data == "addlump")
async def on_toggle_add_lump(
    callback: CallbackQuery,
    state: FSMContext,
    chat_record: Chat,
    conn: sqlite3.Connection,
) -> None:
    data = await state.get_data()
    new_lump = not bool(data.get("is_lump_sum", False))
    await state.update_data(is_lump_sum=new_lump)
    text, kb = _render_add_confirm(data, data["amount"], new_lump, chat_record, conn)
    if callback.message is not None:
        try:
            await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            pass
    await callback.answer("Тип переключён")


@router.callback_query(AddTransaction.waiting_confirm, F.data == "addok")
async def on_confirm(
    callback: CallbackQuery, state: FSMContext, conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    data = await state.get_data()
    is_lump = bool(data.get("is_lump_sum", False))
    check = check_conservation(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        [(data["kind"], data["amount"])],
    )
    if not check.ok:
        # The alert popup is plain text → no spoiler possible: with hide on, mask the number.
        if chat_record.hide_amounts:
            msg = "Не могу записать — операция уведёт баланс в минус."
        else:
            msg = _block_line(check, data["currency"], False)
        await callback.answer(msg, show_alert=True)
        return
    tx = transaction_repo.create(
        conn,
        chat_id=data["chat_db_id"],
        category_id=data["category_id"],
        amount=data["amount"],
        kind=data["kind"],
        source="manual",
        added_by_tg_user_id=callback.from_user.id if callback.from_user else None,
        is_lump_sum=is_lump,
    )
    await state.clear()
    if callback.message is not None:
        lump_mark = " [разовая]" if is_lump else ""
        amount = hide_money(f"{tx.amount:.2f} {data['currency']}", chat_record.hide_amounts)
        await callback.message.edit_text(
            f"✅ Записано (id={tx.id})\n\n"
            f"{_KIND_LABELS[tx.kind]} · {esc(data['category_name'])}{lump_mark} · "
            f"{amount}",
            reply_markup=None,
            parse_mode="HTML",
        )
    await callback.answer("Записано")
    logger.info(
        "tx created id=%s chat_db_id=%s kind=%s amount=%s category=%s lump=%s",
        tx.id, data["chat_db_id"], tx.kind, tx.amount, data["category_name"], is_lump,
    )


def _render_add_confirm(
    data: dict, amount: float, is_lump: bool, chat: Chat, conn: sqlite3.Connection
) -> tuple[str, InlineKeyboardMarkup]:
    kind = data["kind"]
    hide = False  # the record preview is always visible (verification); spoiler only after Save
    flag = " [разовая]" if (kind == "expense" and is_lump) else ""
    lines = [
        "Подтверди:",
        "",
        _KIND_LABELS[kind],
        f"Категория: {esc(data['category_name'])}{flag}",
        f"Сумма: {hide_money(f'{amount:.2f} {chat.currency}', hide)}",
    ]
    if kind == "expense" and not is_lump:
        check = check_today_spend(
            conn, chat.id, chat.timezone, chat.pay_day, new_amount=amount,
            max_daily_plan=chat.max_daily_plan,
        )
        if check.over:
            spent = hide_money(f"{check.today_spent:.2f} {chat.currency}", hide)
            after = hide_money(f"{check.today_after:.2f}", hide)
            target = hide_money(f"{check.target_day:.2f}", hide)
            by = hide_money(f"{check.by:.2f}", hide)
            lines.append("")
            lines.append(
                f"⚠ Сегодня уже потрачено {spent}. "
                f"После операции будет {after}, "
                f"таргет {target}. Превышение: +{by}."
            )
    conservation = check_conservation(
        conn, chat.id, chat.timezone, chat.pay_day, [(kind, amount)]
    )
    rows = []
    if conservation.ok:
        rows.append([InlineKeyboardButton(text="✅ Сохранить", callback_data="addok")])
    else:
        lines.append("")
        lines.append(_block_line(conservation, chat.currency, hide))
    if kind == "expense":
        toggle_label = "🔁 Сделать ежедневной" if is_lump else "🔁 Сделать разовой"
        rows.append([InlineKeyboardButton(text=toggle_label, callback_data="addlump")])
    rows.append(_CANCEL_BUTTON)
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def _block_line(check: ConservationCheck, currency: str, hide: bool) -> str:
    if check.violated == "savings":
        amt = hide_money(f"{check.savings_base:.2f} {currency}", hide)
        return f"🚫 Не могу записать: в копилке только {amt}."
    amt = hide_money(f"{check.wallet_base:.2f} {currency}", hide)
    return f"🚫 Не могу записать: в кошельке только {amt}."


@router.callback_query(F.data == "addno")
async def on_cancel_callback(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message is not None:
        try:
            await callback.message.edit_text("Отменено.", reply_markup=None)
        except Exception:
            pass
    await callback.answer("Отменено")
