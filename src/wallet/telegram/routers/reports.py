import sqlite3
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from wallet.domain.budget import TodayPosition, build_cycle_budget, today_position
from wallet.domain.models import Chat
from wallet.infra.clock import (
    cycle_bounds_utc,
    now_utc,
    to_local,
    today_bounds_utc,
    week_bounds_utc,
)
from wallet.storage import chat_repo, transaction_repo
from wallet.telegram.format import esc, hide_money

router = Router(name="reports")

_KIND_LABELS = {
    "income": "💰 Доходы",
    "expense": "💸 Расходы",
    "saving": "🐷 Накопления",
    "withdrawal": "💵 Возвраты",
}


@router.message(Command("day"))
async def cmd_day(message: Message, conn: sqlite3.Connection, chat_record: Chat) -> None:
    start, end = today_bounds_utc(chat_record.timezone)
    today_local = to_local(now_utc(), chat_record.timezone)
    body = _render_period_expense(
        conn, chat_record, start, end,
        header=f"📅 Сегодня, {today_local.strftime('%d.%m.%Y')}",
    )
    position = today_position(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        max_daily_plan=chat_record.max_daily_plan,
    )
    today_block = _render_today_block(position, chat_record.currency, chat_record.hide_amounts)
    if today_block:
        body += "\n\n" + today_block
    await message.answer(body, parse_mode="HTML")


@router.message(Command("week"))
async def cmd_week(message: Message, conn: sqlite3.Connection, chat_record: Chat) -> None:
    start, end = week_bounds_utc(chat_record.timezone)
    start_local = to_local(start, chat_record.timezone)
    end_local = to_local(end, chat_record.timezone)
    header = (
        f"📆 Неделя {start_local.strftime('%d.%m')} — "
        f"{end_local.strftime('%d.%m')}"
    )
    await message.answer(
        _render_period_expense(conn, chat_record, start, end, header=header),
        parse_mode="HTML",
    )


@router.message(Command("month"))
async def cmd_month(message: Message, conn: sqlite3.Connection, chat_record: Chat) -> None:
    start, end = cycle_bounds_utc(chat_record.timezone, chat_record.pay_day)
    header = _cycle_header(chat_record, start, end, prefix="🗓")
    text = _render_period_overview(conn, chat_record, start, end, header)
    budget = build_cycle_budget(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        max_daily_plan=chat_record.max_daily_plan,
    )
    text += "\n\n" + _render_budget_block(budget, chat_record.currency, chat_record.hide_amounts)
    await message.answer(text, parse_mode="HTML")


@router.message(Command("balance"))
async def cmd_balance(message: Message, conn: sqlite3.Connection, chat_record: Chat) -> None:
    budget = build_cycle_budget(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        max_daily_plan=chat_record.max_daily_plan,
    )
    header = _cycle_header(
        chat_record, budget.period_start_utc, budget.period_end_utc, prefix="💼 Баланс"
    )
    body = _render_budget_block(budget, chat_record.currency, chat_record.hide_amounts)
    position = today_position(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        max_daily_plan=chat_record.max_daily_plan,
    )
    today_block = _render_today_block(position, chat_record.currency, chat_record.hide_amounts)
    parts = [f"{header}\n\n{body}"]
    if today_block:
        parts.append(today_block)
    await message.answer("\n\n".join(parts), parse_mode="HTML")


@router.message(Command("setpayday"))
async def cmd_setpayday(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower()
    if not arg:
        current = chat_record.pay_day
        if current is None:
            await message.answer(
                "Pay day сейчас не задан → бюджет считается до конца календарного месяца.\n\n"
                "Установить: /setpayday <число 1–31>\n"
                "Сбросить:   /setpayday off"
            )
        else:
            start, end = cycle_bounds_utc(chat_record.timezone, current)
            start_local = to_local(start, chat_record.timezone)
            end_local = to_local(end, chat_record.timezone)
            await message.answer(
                f"Pay day = {current} число.\n"
                f"Текущий цикл: {start_local.strftime('%d.%m.%Y')} — "
                f"{end_local.strftime('%d.%m.%Y')} (exclusive).\n\n"
                "Изменить: /setpayday <число> или /setpayday off"
            )
        return

    if arg == "off":
        chat_repo.set_pay_day(conn, chat_record.id, None)
        await message.answer(
            "Pay day сброшен → бюджет снова считается до конца календарного месяца."
        )
        return

    try:
        value = int(arg)
    except ValueError:
        await message.answer("Не похоже на число. Используй /setpayday <1–31> или /setpayday off.")
        return
    if not (1 <= value <= 31):
        await message.answer("Число должно быть от 1 до 31.")
        return

    chat_repo.set_pay_day(conn, chat_record.id, value)
    start, end = cycle_bounds_utc(chat_record.timezone, value)
    start_local = to_local(start, chat_record.timezone)
    end_local = to_local(end, chat_record.timezone)
    await message.answer(
        f"Pay day = {value} число.\n"
        f"Текущий цикл: {start_local.strftime('%d.%m.%Y')} — "
        f"{end_local.strftime('%d.%m.%Y')} (exclusive)."
    )


@router.message(Command("maxplan"))
async def cmd_maxplan(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower().replace(",", ".")
    if not arg:
        current = chat_record.max_daily_plan
        if current is None:
            await message.answer(
                "Потолок дневного плана не задан → план = остаток бюджета / дней до конца цикла.\n\n"
                "Установить: /maxplan <сумма>\n"
                "Снять:      /maxplan off"
            )
        else:
            amt = hide_money(f"{current:.2f} {chat_record.currency}", chat_record.hide_amounts)
            await message.answer(
                f"Потолок дневного плана = {amt}.\n"
                "Если расчётный план выше — показываю потолок.\n\n"
                "Изменить: /maxplan <сумма> или /maxplan off",
                parse_mode="HTML",
            )
        return

    if arg == "off":
        chat_repo.set_max_daily_plan(conn, chat_record.id, None)
        await message.answer("Потолок дневного плана снят.")
        return

    try:
        value = float(arg)
    except ValueError:
        await message.answer("Не похоже на число. Используй /maxplan <сумма> или /maxplan off.")
        return
    if value <= 0:
        await message.answer("Сумма должна быть больше нуля.")
        return

    chat_repo.set_max_daily_plan(conn, chat_record.id, value)
    amt = hide_money(f"{value:.2f} {chat_record.currency}", chat_record.hide_amounts)
    await message.answer(
        f"Потолок дневного плана = {amt}.\n"
        "Если расчётный план выше — показываю потолок, излишек копится к концу цикла.",
        parse_mode="HTML",
    )


@router.message(Command("hide"))
async def cmd_hide(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower()
    if not arg:
        state = "включено" if chat_record.hide_amounts else "выключено"
        await message.answer(
            f"Скрытие сумм сейчас {state}.\n"
            "Суммы прячутся под спойлер — тап открывает.\n\n"
            "Включить:  /hide on\n"
            "Выключить: /hide off"
        )
        return
    if arg in ("on", "вкл", "1"):
        chat_repo.set_hide_amounts(conn, chat_record.id, True)
        await message.answer("Суммы скрыты под спойлер. Тап по сумме — показать.")
        return
    if arg in ("off", "выкл", "0"):
        chat_repo.set_hide_amounts(conn, chat_record.id, False)
        await message.answer("Суммы снова показываются открыто.")
        return
    await message.answer("Используй /hide on или /hide off.")


@router.message(Command("silent"))
async def cmd_silent(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower()
    if not arg:
        state = "включён" if chat_record.silent else "выключен"
        await message.answer(
            f"Тихий режим сейчас {state}.\n"
            "Когда включён — ответы бота приходят без звука.\n\n"
            "Включить:  /silent on\n"
            "Выключить: /silent off"
        )
        return
    if arg in ("on", "вкл", "1"):
        chat_repo.set_silent(conn, chat_record.id, True)
        await message.answer("Тихий режим включён — ответы без звука.")
        return
    if arg in ("off", "выкл", "0"):
        chat_repo.set_silent(conn, chat_record.id, False)
        await message.answer("Тихий режим выключен — звук вернулся.")
        return
    await message.answer("Используй /silent on или /silent off.")


def _cycle_header(chat: Chat, start_utc: datetime, end_utc: datetime, *, prefix: str) -> str:
    if chat.pay_day is None:
        start_local = to_local(start_utc, chat.timezone)
        return f"{prefix} {start_local.strftime('%B %Y')}"
    start_local = to_local(start_utc, chat.timezone)
    end_local = to_local(end_utc, chat.timezone)
    # Newline forces a clean wrap point on narrow phones; NBSP between the
    # dates keeps "DD.MM.YYYY — DD.MM.YYYY" as one unbreakable run.
    return (
        f"{prefix} цикл\n"
        f"{start_local.strftime('%d.%m.%Y')} — "
        f"{end_local.strftime('%d.%m.%Y')}"
    )


def _render_period_expense(
    conn: sqlite3.Connection,
    chat: Chat,
    start: datetime,
    end: datetime,
    *,
    header: str,
) -> str:
    by_cat = transaction_repo.aggregate_by_category(
        conn, chat.id, start, end, kind="expense"
    )
    if not by_cat:
        return f"{header}\n\nРасходов нет."
    total = sum(t for _, _, t in by_cat)
    hide = chat.hide_amounts
    lines = [
        header, "",
        f"💸 Расходы: {hide_money(f'{total:.2f} {chat.currency}', hide)}", "",
    ]
    for name, _, amount in by_cat:
        lines.append(f"• {esc(name)} — {hide_money(f'{amount:.2f}', hide)}")
    return "\n".join(lines)


def _render_period_overview(
    conn: sqlite3.Connection,
    chat: Chat,
    start: datetime,
    end: datetime,
    header: str,
) -> str:
    by_cat = transaction_repo.aggregate_by_category(conn, chat.id, start, end)
    if not by_cat:
        return f"{header}\n\nЗа период пусто."

    grouped: dict[str, list[tuple[str, float]]] = {}
    totals: dict[str, float] = {}
    for name, kind, amount in by_cat:
        grouped.setdefault(kind, []).append((name, amount))
        totals[kind] = totals.get(kind, 0.0) + amount

    hide = chat.hide_amounts
    lines = [header]
    for kind in ("income", "expense", "saving", "withdrawal"):
        if kind not in grouped:
            continue
        lines.append("")
        lines.append(
            f"{_KIND_LABELS[kind]}: {hide_money(f'{totals[kind]:.2f} {chat.currency}', hide)}"
        )
        for name, amount in grouped[kind]:
            lines.append(f"• {esc(name)} — {hide_money(f'{amount:.2f}', hide)}")
    return "\n".join(lines)


def _render_today_block(pos: TodayPosition, currency: str, hide: bool) -> str:
    if pos.target_day <= 0:
        return ""
    head = (
        f"📍 Сегодня: потрачено {hide_money(f'{pos.today_spent:.2f}', hide)}\n"
        f"/ план {hide_money(f'{pos.target_day:.2f} {currency}', hide)}"
    )
    if pos.over:
        over = hide_money(f"{abs(pos.remaining):.2f} {currency}", hide)
        return f"{head}\n⚠ Превышение плана на {over}"
    rem = hide_money(f"{pos.remaining:.2f} {currency}", hide)
    return f"{head}\nОсталось на сегодня: {rem}"


def _render_budget_block(budget, currency: str, hide: bool) -> str:
    days_left = budget.days_remaining()
    daily_spent = budget.expense_total - budget.lump_total
    lines = [
        f"💰 Кошелёк для трат: {hide_money(f'{budget.wallet_balance:.2f} {currency}', hide)}"
    ]
    if budget.savings_balance > 0:
        lines.append(f"🐷 Накоплено: {hide_money(f'{budget.savings_balance:.2f} {currency}', hide)}")
    lines.append("")
    lines.append("В этом цикле:")
    lines.append(f"• Доход: +{hide_money(f'{budget.income_total:.2f} {currency}', hide)}")
    if budget.saving_total > 0:
        lines.append(f"• В накопления: −{hide_money(f'{budget.saving_total:.2f} {currency}', hide)}")
    if budget.lump_total > 0:
        lines.append(f"• Крупные траты: −{hide_money(f'{budget.lump_total:.2f} {currency}', hide)}")
    lines.append(f"• Потрачено ежедневных: −{hide_money(f'{daily_spent:.2f} {currency}', hide)}")
    lines.append("")
    if days_left > 0:
        line = f"На день: {hide_money(f'{budget.remaining_per_day():.2f} {currency}', hide)} × {days_left} дн."
        raw = max(0.0, budget.wallet_balance) / days_left
        if budget.max_daily_plan is not None and raw > budget.max_daily_plan + 1e-9:
            line += f"\n(ограничено лимитом {hide_money(f'{budget.max_daily_plan:.2f} {currency}', hide)})"
        lines.append(line)
    else:
        lines.append("Цикл завершён.")
    return "\n".join(lines)
