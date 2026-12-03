import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from wallet.domain.budget import check_conservation, max_editable_amount
from wallet.domain.models import Chat, PendingTxEdit, SearchSession, Transaction
from wallet.infra.clock import now_utc, to_local
from wallet.infra.log import get_logger
from wallet.storage import (
    category_repo,
    pending_tx_edits_repo,
    search_repo,
    transaction_repo,
)
from wallet.telegram.format import esc, hide_money

MAX_NOTE_CHARS = 200
MAX_CATEGORY_CHARS = 30

logger = get_logger("router.tx_edit")


def _log_edit(tx_id: int, chat_db_id: int, field: str, old, new) -> None:
    logger.info("tx edited id=%s chat_db_id=%s %s: %s -> %s", tx_id, chat_db_id, field, old, new)

router = Router(name="tx_edit")

PAGE_SIZE = 10

_KIND_EMOJI = {"income": "💰", "expense": "💸", "saving": "💼", "withdrawal": "💵"}
_KIND_LABEL = {
    "income": "Доход", "expense": "Расход",
    "saving": "Накопление", "withdrawal": "Возврат",
}
_KIND_FULL = {
    "income": "💰 Доход",
    "expense": "💸 Расход",
    "saving": "💼 Накопление",
    "withdrawal": "💵 Возврат",
}
_CURRENCY_SHORT = {"UAH": "₴", "USD": "$", "EUR": "€"}
_WEEKDAY_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
_DATE_DELTAS = [0, -1, 1, -3, 3, -7, 7]
_DATE_LABELS = {0: "Сегодня", -1: "-1 дн", 1: "+1 дн", -3: "-3 дн", 3: "+3 дн", -7: "-7 дн", 7: "+7 дн"}


@dataclass(frozen=True)
class _ListScope:
    """Курсор списка: страница + опциональная сессия поиска (sid).

    sid=None — глобальный /transactions. Кодируется в один слот callback_data:
    "3" (глобально) или "3.<sid>" (отфильтрованный поиск).
    """
    page: int
    sid: str | None = None


def _parse_scope(token: str) -> _ListScope:
    if "." in token:
        page_str, sid = token.split(".", 1)
        return _ListScope(int(page_str), sid)
    return _ListScope(int(token), None)


def _fmt_scope(scope: _ListScope) -> str:
    if scope.sid:
        return f"{scope.page}.{scope.sid}"
    return str(scope.page)


@router.message(Command("transactions"))
async def cmd_transactions(
    message: Message, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    text, kb = _render_list_page(conn, chat_record, _ListScope(0, None))
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.callback_query(F.data.startswith("txed:"))
async def on_tx_edit(
    callback: CallbackQuery, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    parts = (callback.data or "").split(":")
    if len(parts) < 2:
        await callback.answer()
        return
    action = parts[1]

    try:
        if action == "list":
            await _act_list(callback, conn, chat_record, _parse_scope(parts[2]))
        elif action == "open":
            await _act_open(callback, conn, chat_record, int(parts[2]), _parse_scope(parts[3]))
        elif action == "back":
            await _act_list(callback, conn, chat_record, _parse_scope(parts[2]))
        elif action == "close":
            await _act_close(callback)
        elif action == "m":
            await _act_menu(callback, conn, chat_record, parts)
        elif action == "d":
            await _act_date_delta(
                callback, conn, chat_record,
                int(parts[2]), _parse_scope(parts[3]), int(parts[4]),
            )
        elif action == "dcustom":
            await _act_request_reply(
                callback, conn, chat_record,
                int(parts[2]), _parse_scope(parts[3]), field="date",
                prompt=(
                    "Ответь на это сообщение датой в формате `DD.MM.YYYY` "
                    "или `DD.MM` (тогда возьму текущий год)."
                ),
            )
        elif action == "c":
            await _act_category(
                callback, conn, chat_record,
                int(parts[2]), _parse_scope(parts[3]), int(parts[4]),
            )
        elif action == "cnew":
            await _act_request_reply(
                callback, conn, chat_record,
                int(parts[2]), _parse_scope(parts[3]), field="new_category",
                prompt="Ответь на это сообщение названием новой категории (до 30 симв.).",
            )
        elif action == "nclr":
            await _act_note_clear(
                callback, conn, chat_record, int(parts[2]), _parse_scope(parts[3])
            )
        elif action == "k":
            await _act_kind(
                callback, conn, chat_record,
                int(parts[2]), _parse_scope(parts[3]), parts[4],
            )
        elif action == "lump":
            await _act_lump(callback, conn, chat_record, int(parts[2]), _parse_scope(parts[3]))
        elif action == "del":
            await _act_delete_confirm(callback, conn, chat_record, int(parts[2]), _parse_scope(parts[3]))
        elif action == "delok":
            await _act_delete_apply(callback, conn, chat_record, int(parts[2]), _parse_scope(parts[3]))
        else:
            await callback.answer()
    except (ValueError, IndexError):
        logger.exception("malformed callback data: %s", callback.data)
        await callback.answer("Ошибка данных кнопки", show_alert=True)


async def _act_list(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, scope: _ListScope
) -> None:
    text, kb = _render_list_page(conn, chat, scope)
    await _safe_edit(callback, text, kb)
    await callback.answer()


async def _act_open(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    if callback.message is not None:
        pending_tx_edits_repo.delete(conn, chat.id, callback.message.message_id)
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    text, kb = _render_card(conn, chat, tx, scope)
    await _safe_edit(callback, text, kb)
    await callback.answer()


async def _act_close(callback: CallbackQuery) -> None:
    await _safe_edit(callback, "Закрыто.", None)
    await callback.answer()


async def _act_menu(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, parts: list[str],
) -> None:
    sub = parts[2]
    tx_id = int(parts[3])
    scope = _parse_scope(parts[4])

    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return

    if sub == "date":
        await _safe_edit(callback, _render_card_text(conn, chat, tx), _date_menu_kb(tx, scope, chat.timezone))
    elif sub == "amt":
        cap = max_editable_amount(*_balance_base(conn, chat, tx), tx.kind)
        if cap is not None:
            cap_str = hide_money(f"{cap:.2f} {chat.currency}", chat.hide_amounts)
            extra = f", но не более {cap_str}"
        else:
            extra = ""
        await _act_request_reply(
            callback, conn, chat, tx_id, scope, field="amount",
            prompt=f"Ответь на это сообщение новой суммой (например 76 или 76.50{extra}).",
        )
        return
    elif sub == "note":
        await _safe_edit(callback, _render_card_text(conn, chat, tx), _note_menu_kb(tx, scope))
    elif sub == "nset":
        await _act_request_reply(
            callback, conn, chat, tx_id, scope, field="note",
            prompt="Ответь на это сообщение новым описанием (до 200 симв.).",
        )
        return
    elif sub == "cat":
        await _safe_edit(callback, _render_card_text(conn, chat, tx), _category_picker_kb(conn, tx, scope))
    elif sub == "k":
        await _safe_edit(callback, _render_card_text(conn, chat, tx), _kind_menu_kb(tx, scope))
    else:
        await callback.answer()
        return
    await callback.answer()


async def _act_date_delta(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope, delta_days: int,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    if delta_days == 0:
        new_local = to_local(now_utc(), chat.timezone).replace(hour=12, minute=0, second=0, microsecond=0)
    else:
        current_local = to_local(tx.occurred_at, chat.timezone).replace(hour=12, minute=0, second=0, microsecond=0)
        new_local = current_local + timedelta(days=delta_days)
    transaction_repo.update_occurred_at(conn, tx.id, chat.id, new_local.astimezone(timezone.utc))
    _log_edit(tx.id, chat.id, "date", tx.occurred_at.isoformat(), new_local.isoformat())
    await _refresh_card(callback, conn, chat, tx.id, scope)
    await callback.answer(f"Дата: {new_local.strftime('%d.%m.%Y')}")


async def _act_category(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope, cat_id: int,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    cat = category_repo.get_by_id(conn, cat_id)
    if cat is None or cat.chat_id != chat.id:
        await callback.answer("Категория не найдена", show_alert=True)
        return
    transaction_repo.update_category(conn, tx.id, chat.id, cat.id)
    _log_edit(tx.id, chat.id, "category_id", tx.category_id, cat.id)
    await _refresh_card(callback, conn, chat, tx.id, scope)
    await callback.answer(f"Категория: {cat.name}")


async def _act_note_clear(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    transaction_repo.update_note(conn, tx.id, chat.id, None)
    await _refresh_card(callback, conn, chat, tx.id, scope)
    await callback.answer("Note очищен")


async def _act_kind(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope, new_kind: str,
) -> None:
    if new_kind not in _KIND_LABEL:
        await callback.answer("Неизвестный тип", show_alert=True)
        return
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    check = check_conservation(
        conn, chat.id, chat.timezone, chat.pay_day,
        [(new_kind, tx.amount)], replace=(tx.kind, tx.amount),
    )
    if not check.ok:
        where = "копилку" if check.violated == "savings" else "кошелёк"
        await callback.answer(f"Смена вида уведёт {where} в минус — нельзя.", show_alert=True)
        return
    reset_lump = (tx.kind == "expense") != (new_kind == "expense")
    transaction_repo.update_kind(conn, tx.id, chat.id, new_kind, reset_lump=reset_lump)
    _log_edit(tx.id, chat.id, "kind", tx.kind, new_kind)
    await _refresh_card(callback, conn, chat, tx.id, scope)
    await callback.answer(f"Тип: {_KIND_FULL[new_kind]}")


async def _act_lump(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    if tx.kind != "expense":
        await callback.answer("Тип не expense — переключение разовая/ежедневная не имеет смысла", show_alert=True)
        return
    transaction_repo.update_is_lump_sum(conn, tx.id, chat.id, not tx.is_lump_sum)
    await _refresh_card(callback, conn, chat, tx.id, scope)
    await callback.answer("Переключено")


async def _act_delete_confirm(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    tok = _fmt_scope(scope)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✓ Да, удалить", callback_data=f"txed:delok:{tx.id}:{tok}"),
            InlineKeyboardButton(text="✗ Отмена", callback_data=f"txed:open:{tx.id}:{tok}"),
        ],
    ])
    await _safe_edit(callback, "Удалить эту транзакцию?\n\n" + _render_card_text(conn, chat, tx), kb)
    await callback.answer()


async def _act_delete_apply(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    deleted = transaction_repo.delete(conn, tx_id, chat.id)
    if deleted:
        logger.info("tx deleted id=%s chat_db_id=%s", tx_id, chat.id)
    await _safe_edit(callback, "🗑 Удалено.", _just_back_kb(scope))
    await callback.answer("Удалено")


async def _act_request_reply(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope, *, field: str, prompt: str,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        await callback.answer()
        return
    if callback.message is None:
        await callback.answer()
        return
    msg_id = callback.message.message_id
    back_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Назад", callback_data=f"txed:open:{tx.id}:{_fmt_scope(scope)}")]
    ])
    context_line = f"Редактирую: {esc(_render_row(tx, _category_name(conn, tx.category_id), chat))}"
    await _safe_edit(callback, f"{context_line}\n\n{prompt}", back_kb)
    pending_tx_edits_repo.create(
        conn,
        chat_id=chat.id,
        prompt_msg_id=msg_id,
        transaction_id=tx.id,
        field=field,
        card_msg_id=msg_id,
        list_page=scope.page,
        list_sid=scope.sid,
    )
    await callback.answer()


async def _refresh_card(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat,
    tx_id: int, scope: _ListScope,
) -> None:
    tx = _get_owned_tx(conn, tx_id, chat.id)
    if tx is None:
        await _safe_edit(callback, "Транзакция уже удалена.", _just_back_kb(scope))
        return
    text, kb = _render_card(conn, chat, tx, scope)
    await _safe_edit(callback, text, kb)


def _get_owned_tx(
    conn: sqlite3.Connection, tx_id: int, chat_id: int
) -> Transaction | None:
    tx = transaction_repo.get_by_id(conn, tx_id)
    if tx is None or tx.chat_id != chat_id:
        return None
    return tx


def _render_list_page(
    conn: sqlite3.Connection, chat: Chat, scope: _ListScope
) -> tuple[str, InlineKeyboardMarkup]:
    if scope.sid:
        session = search_repo.get_session(conn, chat.id, scope.sid)
        if session is not None:
            return _render_filtered_page(conn, chat, session, scope)
        # сессия поиска истекла (TTL) — деградируем на глобальный список
        scope = _ListScope(scope.page, None)

    total = transaction_repo.count_for_chat(conn, chat.id)
    if total == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Закрыть", callback_data="txed:close")]
        ])
        return "Транзакций пока нет.", kb

    page = max(0, scope.page)
    offset = page * PAGE_SIZE
    if offset >= total:
        page = max(0, (total - 1) // PAGE_SIZE)
        offset = page * PAGE_SIZE

    txs = transaction_repo.list_recent(conn, chat.id, limit=PAGE_SIZE, offset=offset)
    cats = _cats_by_id(conn, (t.category_id for t in txs))

    rows: list[list[InlineKeyboardButton]] = []
    for t in txs:
        rows.append([InlineKeyboardButton(
            text=_render_row(t, cats.get(t.category_id), chat),
            callback_data=f"txed:open:{t.id}:{_fmt_scope(_ListScope(page, None))}",
        )])

    nav: list[InlineKeyboardButton] = []
    has_newer = page > 0
    has_older = (offset + PAGE_SIZE) < total
    if has_newer:
        nav.append(InlineKeyboardButton(
            text="Новее →",
            callback_data=f"txed:list:{_fmt_scope(_ListScope(page - 1, None))}",
        ))
    nav.append(InlineKeyboardButton(text="Закрыть", callback_data="txed:close"))
    if has_older:
        nav.append(InlineKeyboardButton(
            text="← Старее",
            callback_data=f"txed:list:{_fmt_scope(_ListScope(page + 1, None))}",
        ))
    rows.append(nav)

    last_idx = offset + len(txs)
    header = f"Транзакции {offset + 1}–{last_idx} из {total}"
    return header, InlineKeyboardMarkup(inline_keyboard=rows)


def _render_filtered_page(
    conn: sqlite3.Connection, chat: Chat, session: SearchSession, scope: _ListScope
) -> tuple[str, InlineKeyboardMarkup]:
    total = transaction_repo.count_by_filters(conn, chat.id, session.filter)
    if total == 0:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Закрыть", callback_data="txed:close")]
        ])
        return f"{session.header}\n\nНичего не найдено.", kb

    page = max(0, scope.page)
    offset = page * PAGE_SIZE
    if offset >= total:
        page = max(0, (total - 1) // PAGE_SIZE)
        offset = page * PAGE_SIZE

    sid = session.sid
    txs = transaction_repo.list_by_filters(conn, chat.id, session.filter, limit=PAGE_SIZE, offset=offset)
    cats = _cats_by_id(conn, (t.category_id for t in txs))

    rows: list[list[InlineKeyboardButton]] = []
    for t in txs:
        rows.append([InlineKeyboardButton(
            text=_render_row(t, cats.get(t.category_id), chat),
            callback_data=f"txed:open:{t.id}:{_fmt_scope(_ListScope(page, sid))}",
        )])

    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            text="Новее →",
            callback_data=f"txed:list:{_fmt_scope(_ListScope(page - 1, sid))}",
        ))
    nav.append(InlineKeyboardButton(text="Закрыть", callback_data="txed:close"))
    if (offset + PAGE_SIZE) < total:
        nav.append(InlineKeyboardButton(
            text="← Старее",
            callback_data=f"txed:list:{_fmt_scope(_ListScope(page + 1, sid))}",
        ))
    rows.append(nav)

    last_idx = offset + len(txs)
    header = f"{session.header}\n\nНайдено {offset + 1}–{last_idx} из {total}"
    return header, InlineKeyboardMarkup(inline_keyboard=rows)


def render_search_list(
    conn: sqlite3.Connection, chat: Chat, sid: str, page: int = 0
) -> tuple[str, InlineKeyboardMarkup]:
    return _render_list_page(conn, chat, _ListScope(page, sid))


def render_search_card(
    conn: sqlite3.Connection, chat: Chat, tx: Transaction, sid: str
) -> tuple[str, InlineKeyboardMarkup]:
    return _render_card(conn, chat, tx, _ListScope(0, sid))


def _render_row(t: Transaction, cat_name: str | None, chat: Chat) -> str:
    emoji = _KIND_EMOJI.get(t.kind, "·")
    when = to_local(t.occurred_at, chat.timezone).strftime("%d.%m")
    cat = cat_name or "???"
    cur = _CURRENCY_SHORT.get(chat.currency, chat.currency)
    if chat.hide_amounts:
        base = f"{emoji} {when} {cat} •••"
    else:
        base = f"{emoji} {when} {cat} {_fmt_amount(t.amount)}{cur}"
    if t.note:
        budget = max(0, 50 - len(base) - 3)
        if budget > 3:
            note = t.note if len(t.note) <= budget else t.note[: budget - 1] + "…"
            return f"{base} · {note}"
    return base


def _fmt_amount(amount: float) -> str:
    if abs(amount - round(amount)) < 0.005:
        return f"{int(round(amount))}"
    return f"{amount:.2f}"


def _render_card(
    conn: sqlite3.Connection, chat: Chat, tx: Transaction, scope: _ListScope
) -> tuple[str, InlineKeyboardMarkup]:
    return _render_card_text(conn, chat, tx), _card_kb(tx, scope)


def _render_card_text(conn: sqlite3.Connection, chat: Chat, tx: Transaction) -> str:
    cat = category_repo.get_by_id(conn, tx.category_id)
    cat_name = cat.name if cat else "Категория удалена"
    local_dt = to_local(tx.occurred_at, chat.timezone)
    weekday = _WEEKDAY_RU[local_dt.weekday()]
    amount = hide_money(f"{tx.amount:.2f} {chat.currency}", chat.hide_amounts)
    lines = [
        f"{_KIND_FULL[tx.kind]} · {esc(cat_name)} · {amount}",
        f"📅 {local_dt.strftime('%d.%m.%Y')} ({weekday})",
    ]
    if tx.note:
        lines.append(f"📝 {esc(tx.note)}")
    else:
        lines.append("📝 (нет описания)")
    if tx.kind == "expense":
        lines.append(f"🏷 {'разовая' if tx.is_lump_sum else 'ежедневная'}")
    lines.append("")
    lines.append(f"Источник: {_source_label(tx.source)}")
    return "\n".join(lines)


def _card_kb(tx: Transaction, scope: _ListScope) -> InlineKeyboardMarkup:
    tok = _fmt_scope(scope)
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text="📅 Дата", callback_data=f"txed:m:date:{tx.id}:{tok}"),
            InlineKeyboardButton(text="💰 Сумма", callback_data=f"txed:m:amt:{tx.id}:{tok}"),
        ],
        [
            InlineKeyboardButton(text="📂 Категория", callback_data=f"txed:m:cat:{tx.id}:{tok}"),
            InlineKeyboardButton(text="📝 Note", callback_data=f"txed:m:note:{tx.id}:{tok}"),
        ],
    ]
    kind_row = [InlineKeyboardButton(text="🔄 Тип", callback_data=f"txed:m:k:{tx.id}:{tok}")]
    if tx.kind == "expense":
        label = "🔁 → ежедневная" if tx.is_lump_sum else "🔁 → разовая"
        kind_row.append(InlineKeyboardButton(text=label, callback_data=f"txed:lump:{tx.id}:{tok}"))
    rows.append(kind_row)
    rows.append([InlineKeyboardButton(text="🗑 Удалить", callback_data=f"txed:del:{tx.id}:{tok}")])
    rows.append([InlineKeyboardButton(text="← К списку", callback_data=f"txed:back:{tok}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _date_menu_kb(tx: Transaction, scope: _ListScope, tz: str) -> InlineKeyboardMarkup:
    tok = _fmt_scope(scope)
    today_local = to_local(now_utc(), tz).date()
    tx_local = to_local(tx.occurred_at, tz).date()
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for delta in _DATE_DELTAS:
        if delta == 0:
            marker = "✓ " if today_local == tx_local else ""
        else:
            marker = ""
        row.append(InlineKeyboardButton(
            text=f"{marker}{_DATE_LABELS[delta]}",
            callback_data=f"txed:d:{tx.id}:{tok}:{delta}",
        ))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(
        text="✏ Свой ввод (reply)", callback_data=f"txed:dcustom:{tx.id}:{tok}"
    )])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data=f"txed:open:{tx.id}:{tok}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _note_menu_kb(tx: Transaction, scope: _ListScope) -> InlineKeyboardMarkup:
    tok = _fmt_scope(scope)
    rows = [[InlineKeyboardButton(
        text="✏ Изменить (reply)", callback_data=f"txed:m:nset:{tx.id}:{tok}"
    )]]
    if tx.note:
        rows.append([InlineKeyboardButton(
            text="🗑 Очистить", callback_data=f"txed:nclr:{tx.id}:{tok}"
        )])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data=f"txed:open:{tx.id}:{tok}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _category_picker_kb(
    conn: sqlite3.Connection, tx: Transaction, scope: _ListScope
) -> InlineKeyboardMarkup:
    tok = _fmt_scope(scope)
    cats = category_repo.list_for_chat(conn, tx.chat_id, kind=tx.kind)
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for c in cats:
        marker = "✓ " if c.id == tx.category_id else ""
        row.append(InlineKeyboardButton(
            text=f"{marker}{c.name}",
            callback_data=f"txed:c:{tx.id}:{tok}:{c.id}",
        ))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(
        text="✏ Создать новую", callback_data=f"txed:cnew:{tx.id}:{tok}"
    )])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data=f"txed:open:{tx.id}:{tok}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _kind_menu_kb(tx: Transaction, scope: _ListScope) -> InlineKeyboardMarkup:
    tok = _fmt_scope(scope)
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for k in ("expense", "income", "saving", "withdrawal"):
        marker = "✓ " if k == tx.kind else ""
        row.append(InlineKeyboardButton(
            text=f"{marker}{_KIND_FULL[k]}",
            callback_data=f"txed:k:{tx.id}:{tok}:{k}",
        ))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton(text="← Назад", callback_data=f"txed:open:{tx.id}:{tok}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _just_back_kb(scope: _ListScope) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← К списку", callback_data=f"txed:list:{_fmt_scope(scope)}")]
    ])


def _source_label(source: str) -> str:
    return {
        "text": "текстовое сообщение",
        "voice": "голосовое сообщение",
        "receipt": "фото чека",
        "manual": "вручную (/add)",
    }.get(source, source)


def _category_name(conn: sqlite3.Connection, category_id: int) -> str | None:
    cat = category_repo.get_by_id(conn, category_id)
    return cat.name if cat else None


def _cats_by_id(
    conn: sqlite3.Connection, category_ids: Iterable[int]
) -> dict[int, str]:
    ids = list({cid for cid in category_ids})
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = conn.execute(
        f"SELECT id, name FROM categories WHERE id IN ({placeholders})", ids
    ).fetchall()
    return {r["id"]: r["name"] for r in rows}


async def _safe_edit(
    callback: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None
) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        try:
            await callback.message.answer(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            logger.exception("failed to render tx_edit message")


async def maybe_handle_tx_edit_reply(
    message: Message,
    text: str,
    conn: sqlite3.Connection,
    chat: Chat,
) -> bool:
    if message.reply_to_message is None:
        return False
    edit = pending_tx_edits_repo.get_by_prompt_msg(
        conn, chat.id, message.reply_to_message.message_id
    )
    if edit is None:
        return False

    tx = transaction_repo.get_by_id(conn, edit.transaction_id)
    if tx is None or tx.chat_id != chat.id:
        pending_tx_edits_repo.delete(conn, chat.id, edit.prompt_msg_id)
        await message.reply("Транзакция уже удалена.")
        return True

    if edit.field == "amount":
        await _apply_amount(message, edit, text, conn, chat, tx=tx)
    elif edit.field == "note":
        await _apply_note(message, edit, text, conn, chat)
    elif edit.field == "date":
        await _apply_date(message, edit, text, conn, chat)
    elif edit.field == "new_category":
        await _apply_new_category(message, edit, text, conn, chat, tx_kind=tx.kind)
    else:
        logger.warning("unknown tx_edit field: %s", edit.field)
        pending_tx_edits_repo.delete(conn, chat.id, edit.prompt_msg_id)
    return True


def _balance_base(
    conn: sqlite3.Connection, chat: Chat, tx: Transaction
) -> tuple[float, float]:
    """Кошелёк и копилка без учёта вклада самой tx (для потолка правки)."""
    check = check_conservation(
        conn, chat.id, chat.timezone, chat.pay_day, [], replace=(tx.kind, tx.amount)
    )
    return check.wallet_base, check.savings_base


async def _apply_amount(
    message: Message, edit: PendingTxEdit, text: str,
    conn: sqlite3.Connection, chat: Chat, *, tx: Transaction,
) -> None:
    try:
        amount = float(text.strip().replace(",", "."))
    except ValueError:
        await message.reply("Не похоже на число. Ответь, например, 76 или 76.50.")
        return
    if amount <= 0:
        await message.reply("Сумма должна быть больше нуля.")
        return
    check = check_conservation(
        conn, chat.id, chat.timezone, chat.pay_day,
        [(tx.kind, amount)], replace=(tx.kind, tx.amount),
    )
    if not check.ok:
        cap = max_editable_amount(check.wallet_base, check.savings_base, tx.kind)
        if chat.hide_amounts or cap is None:
            await message.reply("Так нельзя — баланс уйдёт в минус.")
        else:
            await message.reply(
                f"Так нельзя — баланс уйдёт в минус. Введи не больше {cap:.2f} {chat.currency}."
            )
        return
    transaction_repo.update_amount(conn, edit.transaction_id, chat.id, amount)
    _log_edit(edit.transaction_id, chat.id, "amount", tx.amount, amount)
    amount_str = hide_money(f"{amount:.2f} {chat.currency}", chat.hide_amounts)
    await _finalize_reply(
        message, edit, conn, chat,
        confirmation=f"✓ Сумма: {amount_str}",
    )


async def _apply_note(
    message: Message, edit: PendingTxEdit, text: str,
    conn: sqlite3.Connection, chat: Chat,
) -> None:
    note = text.strip()
    if not note:
        await message.reply("Описание пустое — игнорирую. Используй «🗑 Очистить» если хочешь убрать.")
        return
    if len(note) > MAX_NOTE_CHARS:
        await message.reply(f"Слишком длинно (макс {MAX_NOTE_CHARS} симв.). Сократи.")
        return
    transaction_repo.update_note(conn, edit.transaction_id, chat.id, note)
    await _finalize_reply(
        message, edit, conn, chat,
        confirmation=f"✓ Note: {esc(note)}",
    )


async def _apply_date(
    message: Message, edit: PendingTxEdit, text: str,
    conn: sqlite3.Connection, chat: Chat,
) -> None:
    raw = text.strip()
    tz = ZoneInfo(chat.timezone)
    parsed: datetime | None = None
    for fmt in ("%d.%m.%Y", "%d.%m"):
        try:
            d = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        if fmt == "%d.%m":
            d = d.replace(year=datetime.now(tz).year)
        parsed = d.replace(hour=12, minute=0, second=0, microsecond=0, tzinfo=tz)
        break
    if parsed is None:
        await message.reply(
            "Не распознал. Ответь датой в формате `DD.MM.YYYY` или `DD.MM`."
        )
        return
    transaction_repo.update_occurred_at(
        conn, edit.transaction_id, chat.id, parsed.astimezone(timezone.utc)
    )
    _log_edit(edit.transaction_id, chat.id, "date", None, parsed.isoformat())
    await _finalize_reply(
        message, edit, conn, chat,
        confirmation=f"✓ Дата: {parsed.strftime('%d.%m.%Y')}",
    )


async def _apply_new_category(
    message: Message, edit: PendingTxEdit, text: str,
    conn: sqlite3.Connection, chat: Chat, *, tx_kind: str,
) -> None:
    name = text.strip().rstrip(".,;!?")
    if not name or name.startswith("/"):
        await message.reply("Имя пустое или начинается с /. Попробуй ещё раз.")
        return
    if len(name) > MAX_CATEGORY_CHARS:
        await message.reply(f"Имя слишком длинное (макс {MAX_CATEGORY_CHARS} симв.). Сократи.")
        return

    existing = category_repo.get_by_name(conn, chat.id, name)
    if existing is not None:
        if existing.kind != tx_kind:
            await message.reply(
                f"Категория «{existing.name}» уже есть, но для типа "
                f"{_KIND_FULL[existing.kind]}. Переименуй или выбери другую."
            )
            return
        if existing.is_archived:
            category_repo.set_archived(conn, existing.id, False)
        cat = category_repo.get_by_id(conn, existing.id)
    else:
        cat = category_repo.create(conn, chat.id, name, tx_kind)
    transaction_repo.update_category(conn, edit.transaction_id, chat.id, cat.id)
    _log_edit(edit.transaction_id, chat.id, "category_id", None, cat.id)
    await _finalize_reply(
        message, edit, conn, chat,
        confirmation=f"✓ Категория: {esc(cat.name)}",
    )


async def _finalize_reply(
    message: Message, edit: PendingTxEdit,
    conn: sqlite3.Connection, chat: Chat, *, confirmation: str,
) -> None:
    pending_tx_edits_repo.delete(conn, chat.id, edit.prompt_msg_id)
    if message.bot is None:
        return
    scope = _ListScope(edit.list_page, edit.list_sid)
    refreshed = await _refresh_card_by_id(
        message.bot, conn, chat,
        tx_id=edit.transaction_id,
        card_msg_id=edit.card_msg_id,
        tg_chat_id=message.chat.id,
        scope=scope,
    )
    if not refreshed:
        tx = transaction_repo.get_by_id(conn, edit.transaction_id)
        if tx is None or tx.chat_id != chat.id:
            return
        text, kb = _render_card(conn, chat, tx, scope)
        try:
            await message.reply(
                f"{confirmation}\n\n{text}", reply_markup=kb, parse_mode="HTML"
            )
        except Exception:
            logger.exception("failed to render refreshed card after reply")


async def _refresh_card_by_id(
    bot: Bot, conn: sqlite3.Connection, chat: Chat,
    *, tx_id: int, card_msg_id: int, tg_chat_id: int, scope: _ListScope,
) -> bool:
    tx = transaction_repo.get_by_id(conn, tx_id)
    if tx is None or tx.chat_id != chat.id:
        return False
    text, kb = _render_card(conn, chat, tx, scope)
    try:
        await bot.edit_message_text(
            chat_id=tg_chat_id,
            message_id=card_msg_id,
            text=text,
            reply_markup=kb,
            parse_mode="HTML",
        )
        return True
    except Exception:
        return False
