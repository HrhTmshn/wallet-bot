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

from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import chat_repo, report_repo
from wallet.telegram.format import hide_money
from wallet.telegram.states import Settings

logger = get_logger("router.settings")

router = Router(name="settings")

_PERIOD_LABEL = {"day": "День", "week": "Неделя", "month": "Месяц"}
_THEME_WORD = {"light": "светлая", "dark": "тёмная"}


def _onoff(value: bool) -> str:
    return "вкл" if value else "выкл"


def _payday_word(chat: Chat) -> str:
    return f"{chat.pay_day} число" if chat.pay_day else "календарный месяц"


def _maxplan_word(chat: Chat) -> str:
    if chat.max_daily_plan is None:
        return "не задан"
    return hide_money(f"{chat.max_daily_plan:.2f} {chat.currency}", chat.hide_amounts)


def _parse_hhmm(s: str) -> tuple[int, int] | None:
    hh, sep, mm = s.partition(":")
    if not sep or not (hh.isdigit() and mm.isdigit()):
        return None
    h, m = int(hh), int(mm)
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def _schedule_map(conn: sqlite3.Connection, chat_id: int) -> dict[str, tuple[int, int]]:
    return {p: (h, m) for p, h, m in report_repo.list_for_chat(conn, chat_id)}


def _panel_markup(
    chat: Chat, schedule: dict[str, tuple[int, int]]
) -> InlineKeyboardMarkup:
    theme_word = _THEME_WORD.get(chat.chart_theme, chat.chart_theme)
    # Short settings go 2 per row, so the header with the values doesn't scroll away.
    # Auto-reports stay one per row: the labels are long (period + time + action).
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text=f"🔕 Тихий: {_onoff(chat.silent)}", callback_data="set:tog:silent"),
            InlineKeyboardButton(text=f"🙈 Суммы: {_onoff(chat.hide_amounts)}", callback_data="set:tog:hide"),
        ],
        [
            InlineKeyboardButton(text=f"🐷 Копилка: {_onoff(chat.hide_savings)}", callback_data="set:tog:savings"),
            InlineKeyboardButton(text=f"🎨 Тема: {theme_word}", callback_data="set:tog:theme"),
        ],
        [
            InlineKeyboardButton(text="💰 День зарплаты", callback_data="set:payday"),
            InlineKeyboardButton(text="🎯 Потолок плана", callback_data="set:maxplan"),
        ],
    ]
    for period in report_repo.PERIODS:
        hm = schedule.get(period)
        if hm:
            label = f"📊 {_PERIOD_LABEL[period]} {hm[0]:02d}:{hm[1]:02d} — изменить"
        else:
            label = f"📊 {_PERIOD_LABEL[period]} — включить"
        rows.append([InlineKeyboardButton(text=label, callback_data=f"set:ar:{period}")])
    # Categories and command order are separate UIs (their routers catch "cat:"/"cmd:").
    rows.append([
        InlineKeyboardButton(text="📂 Категории", callback_data="cat:list"),
        InlineKeyboardButton(text="📋 Порядок команд", callback_data="cmd:list"),
    ])
    rows.append([InlineKeyboardButton(text="Закрыть", callback_data="set:close")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _render_panel(
    chat: Chat, schedule: dict[str, tuple[int, int]]
) -> tuple[str, InlineKeyboardMarkup]:
    lines = [
        "⚙️ <b>Настройки этого чата</b>",
        "",
        f"🔕 Тихий режим — {_onoff(chat.silent)}",
        f"🙈 Скрывать суммы — {_onoff(chat.hide_amounts)}",
        f"🐷 Скрывать копилку — {_onoff(chat.hide_savings)}",
        f"🎨 Тема графиков — {_THEME_WORD.get(chat.chart_theme, chat.chart_theme)}",
        "",
        f"💰 День зарплаты — {_payday_word(chat)}",
        f"🎯 Потолок плана — {_maxplan_word(chat)}",
        "",
        "📊 Авто-отчёты:",
    ]
    for period in report_repo.PERIODS:
        hm = schedule.get(period)
        when = f"{hm[0]:02d}:{hm[1]:02d}" if hm else "выкл"
        lines.append(f"• {_PERIOD_LABEL[period]} — {when}")
    return "\n".join(lines), _panel_markup(chat, schedule)


async def _safe_edit(callback: CallbackQuery, text: str, kb) -> None:
    if callback.message is None:
        return
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


async def _rerender(callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat) -> None:
    text, kb = _render_panel(chat, _schedule_map(conn, chat.id))
    await _safe_edit(callback, text, kb)
    await callback.answer()


@router.message(Command("settings"))
async def cmd_settings(
    message: Message, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    text, kb = _render_panel(chat_record, _schedule_map(conn, chat_record.id))
    await message.answer(text, reply_markup=kb, parse_mode="HTML")
    logger.info("/settings chat_id=%s", message.chat.id)


@router.callback_query(F.data.startswith("set:"))
async def on_settings(
    callback: CallbackQuery, conn: sqlite3.Connection, chat_record: Chat,
    state: FSMContext,
) -> None:
    parts = (callback.data or "").split(":")
    action = parts[1] if len(parts) >= 2 else ""

    try:
        if action == "tog":
            await _toggle(callback, conn, chat_record, parts[2])
        elif action == "ar":
            await _ar_prompt(callback, chat_record, state, parts[2])
        elif action == "payday":
            await _enter_reply(
                callback, state, Settings.waiting_payday,
                f"💰 День зарплаты — сейчас {_payday_word(chat_record)}.\n"
                "Пришли число 1–31 ответом, или off (вернуть календарный месяц).",
            )
        elif action == "maxplan":
            await _enter_reply(
                callback, state, Settings.waiting_maxplan,
                f"🎯 Потолок дневного плана — сейчас {_maxplan_word(chat_record)}.\n"
                "Пришли сумму ответом, или off (снять потолок).",
            )
        elif action == "cancel":
            await state.clear()
            await _rerender(callback, conn, chat_record)
        elif action == "close":
            await _safe_edit(callback, "Настройки закрыты. Открыть снова — /settings.", None)
            await callback.answer()
        else:
            await callback.answer()
    except (ValueError, IndexError):
        logger.exception("malformed settings callback: %s", callback.data)
        await callback.answer("Ошибка данных кнопки", show_alert=True)


async def _toggle(
    callback: CallbackQuery, conn: sqlite3.Connection, chat: Chat, key: str
) -> None:
    if key == "silent":
        fresh = chat_repo.set_silent(conn, chat.id, not chat.silent)
    elif key == "hide":
        fresh = chat_repo.set_hide_amounts(conn, chat.id, not chat.hide_amounts)
    elif key == "savings":
        fresh = chat_repo.set_hide_savings(conn, chat.id, not chat.hide_savings)
    elif key == "theme":
        new_theme = "dark" if chat.chart_theme == "light" else "light"
        fresh = chat_repo.set_chart_theme(conn, chat.id, new_theme)
    else:
        await callback.answer()
        return
    logger.info("settings toggle %s chat_db_id=%s", key, chat.id)
    await _rerender(callback, conn, fresh or chat)


async def _ar_prompt(
    callback: CallbackQuery, chat: Chat, state: FSMContext, period: str
) -> None:
    if period not in report_repo.PERIODS:
        await callback.answer()
        return
    await state.set_state(Settings.waiting_autoreport_time)
    panel_msg = callback.message
    await state.update_data(
        ar_period=period,
        panel_chat_id=panel_msg.chat.id if panel_msg else None,
        panel_message_id=panel_msg.message_id if panel_msg else None,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="set:cancel")],
    ])
    await _safe_edit(
        callback,
        f"Авто-отчёт «{_PERIOD_LABEL[period].lower()}» — пришли время ответом "
        "в формате ЧЧ:ММ (например 21:00).\nЧтобы выключить — напиши off.",
        kb,
    )
    await callback.answer()


async def _enter_reply(
    callback: CallbackQuery, state: FSMContext, new_state, prompt: str
) -> None:
    await state.set_state(new_state)
    panel = callback.message
    await state.update_data(
        panel_chat_id=panel.chat.id if panel else None,
        panel_message_id=panel.message_id if panel else None,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="set:cancel")],
    ])
    await _safe_edit(callback, prompt, kb)
    await callback.answer()


async def _rerender_panel(
    message: Message, conn: sqlite3.Connection, chat_id: int, data: dict
) -> None:
    fresh = chat_repo.get_by_id(conn, chat_id)
    if fresh is None:
        return
    text, kb = _render_panel(fresh, _schedule_map(conn, chat_id))
    panel_chat_id = data.get("panel_chat_id")
    panel_message_id = data.get("panel_message_id")
    if panel_chat_id is not None and panel_message_id is not None and message.bot is not None:
        try:
            await message.bot.edit_message_text(
                text, chat_id=panel_chat_id, message_id=panel_message_id,
                reply_markup=kb, parse_mode="HTML",
            )
            return
        except Exception:
            pass
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(Settings.waiting_autoreport_time)
async def on_autoreport_time(
    message: Message, state: FSMContext, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    raw = (message.text or "").strip().lower()
    if raw.startswith("/"):
        return  # let command handlers (e.g. /cancel) take over

    data = await state.get_data()
    period = data.get("ar_period")
    if period not in report_repo.PERIODS:
        await state.clear()
        return

    if raw in ("off", "выкл", "выключить"):
        report_repo.disable(conn, chat_record.id, period)
        logger.info("settings autoreport off %s chat_db_id=%s", period, chat_record.id)
    else:
        hm = _parse_hhmm(raw)
        if hm is None:
            await message.answer(
                "Время в формате ЧЧ:ММ, например 21:00. Или напиши off, чтобы выключить."
            )
            return  # keep state for another try
        report_repo.set_schedule(conn, chat_record.id, period, hm[0], hm[1])
        logger.info(
            "settings autoreport set %s %02d:%02d chat_db_id=%s",
            period, hm[0], hm[1], chat_record.id,
        )

    await state.clear()
    await _rerender_panel(message, conn, chat_record.id, data)


@router.message(Settings.waiting_payday)
async def on_payday(
    message: Message, state: FSMContext, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    raw = (message.text or "").strip().lower()
    if raw.startswith("/"):
        return

    if raw in ("off", "выкл"):
        chat_repo.set_pay_day(conn, chat_record.id, None)
        logger.info("settings payday off chat_db_id=%s", chat_record.id)
    else:
        try:
            value = int(raw)
        except ValueError:
            await message.answer("Нужно число 1–31, например 10. Или напиши off.")
            return
        if not (1 <= value <= 31):
            await message.answer("Число должно быть от 1 до 31. Или напиши off.")
            return
        chat_repo.set_pay_day(conn, chat_record.id, value)
        logger.info("settings payday set %s chat_db_id=%s", value, chat_record.id)

    data = await state.get_data()
    await state.clear()
    await _rerender_panel(message, conn, chat_record.id, data)


@router.message(Settings.waiting_maxplan)
async def on_maxplan(
    message: Message, state: FSMContext, conn: sqlite3.Connection, chat_record: Chat
) -> None:
    raw = (message.text or "").strip().lower().replace(",", ".")
    if raw.startswith("/"):
        return

    if raw in ("off", "выкл"):
        chat_repo.set_max_daily_plan(conn, chat_record.id, None)
        logger.info("settings maxplan off chat_db_id=%s", chat_record.id)
    else:
        try:
            value = float(raw)
        except ValueError:
            await message.answer("Не похоже на число. Пришли сумму или напиши off.")
            return
        if value <= 0:
            await message.answer("Сумма должна быть больше нуля. Или напиши off.")
            return
        chat_repo.set_max_daily_plan(conn, chat_record.id, value)
        logger.info("settings maxplan set %s chat_db_id=%s", value, chat_record.id)

    data = await state.get_data()
    await state.clear()
    await _rerender_panel(message, conn, chat_record.id, data)
