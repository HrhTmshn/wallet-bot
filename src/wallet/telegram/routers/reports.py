import sqlite3
from datetime import datetime

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from wallet.ai.interfaces import AdviceGenerator
from wallet.domain.budget import TodayPosition, build_cycle_budget, today_position
from wallet.domain.models import Chat
from wallet.infra.clock import (
    cycle_bounds_utc,
    now_utc,
    to_local,
    today_bounds_utc,
    week_bounds_utc,
)
from wallet.infra.log import get_logger
from wallet.storage import chat_repo, transaction_repo
from wallet.telegram import charts, report_sender
from wallet.telegram.format import esc, hide_money, money

logger = get_logger("reports")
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
    text += "\n\n" + _render_budget_block(
        budget, chat_record.currency, chat_record.hide_amounts,
        show_breakdown=False, show_savings=not chat_record.hide_savings,
    )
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
    body = _render_budget_block(
        budget, chat_record.currency, chat_record.hide_amounts,
        show_daily_plan=False, show_savings=not chat_record.hide_savings,
    )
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


@router.message(Command("hidesavings"))
async def cmd_hidesavings(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower()
    if not arg:
        state = "включено" if chat_record.hide_savings else "выключено"
        await message.answer(
            f"Скрытие накоплений сейчас {state}.\n"
            "Когда включено — копилка не показывается в /balance и /month, "
            "но продолжает вычитаться из кошелька. Посмотреть её отдельно — /savings.\n\n"
            "Включить:  /hidesavings on\n"
            "Выключить: /hidesavings off"
        )
        return
    if arg in ("on", "вкл", "1"):
        chat_repo.set_hide_savings(conn, chat_record.id, True)
        await message.answer("Накопления скрыты из баланса. Посмотреть — /savings.")
        return
    if arg in ("off", "выкл", "0"):
        chat_repo.set_hide_savings(conn, chat_record.id, False)
        await message.answer("Накопления снова показываются в балансе.")
        return
    await message.answer("Используй /hidesavings on или /hidesavings off.")


@router.message(Command("savings"))
async def cmd_savings(message: Message, conn: sqlite3.Connection, chat_record: Chat) -> None:
    budget = build_cycle_budget(
        conn, chat_record.id, chat_record.timezone, chat_record.pay_day,
        max_daily_plan=chat_record.max_daily_plan,
    )
    await message.answer(
        _render_savings_block(budget, chat_record.currency, chat_record.hide_amounts),
        parse_mode="HTML",
    )


_CHART_PERIODS = {
    "day": "day", "день": "day", "сегодня": "day", "d": "day",
    "week": "week", "неделя": "week", "w": "week",
    "month": "month", "месяц": "month", "цикл": "month", "m": "month",
}


def _parse_chart_args(raw: str | None) -> tuple[str, int]:
    period, back = "month", 0
    for tok in (raw or "").lower().split():
        if tok in _CHART_PERIODS:
            period = _CHART_PERIODS[tok]
        elif tok.isdigit():
            back = int(tok)
    return period, back


@router.message(Command("chart"))
async def cmd_chart(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
    advice_generator: AdviceGenerator,
) -> None:
    period, back = _parse_chart_args(command.args)
    sent = await report_sender.send_report(
        message.bot, conn, chat_record, period, back, advice_generator
    )
    if not sent:
        _, _, label = charts.period_bounds(chat_record, period, back)
        await message.answer(f"За период {label} расходов нет — графика не будет.")


_AUTOREPORT_WHEN = {
    "day": "каждый день",
    "week": "каждый понедельник (за прошлую неделю)",
    "month": "в начале цикла — день зарплаты или 1-е (за прошлый цикл)",
}
_AUTOREPORT_LABEL = {"day": "день", "week": "неделя", "month": "месяц"}


def _fmt_schedule(rows: list[tuple[str, int, int]]) -> str:
    return "\n".join(
        f"• {_AUTOREPORT_LABEL.get(p, p)} — {h:02d}:{m:02d}" for p, h, m in rows
    )


def _parse_hhmm(s: str) -> tuple[int, int] | None:
    hh, sep, mm = s.partition(":")
    if not sep or not (hh.isdigit() and mm.isdigit()):
        return None
    h, m = int(hh), int(mm)
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


@router.message(Command("autoreport"))
async def cmd_autoreport(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    from wallet.storage import report_repo

    args = (command.args or "").strip().lower().split()
    if not args:
        rows = report_repo.list_for_chat(conn, chat_record.id)
        if rows:
            await message.answer(
                "Авто-отчёты включены:\n" + _fmt_schedule(rows)
                + "\n\nВыключить один: /autoreport <период> off; все: /autoreport off"
            )
        else:
            await message.answer(
                "Авто-отчёты выключены (по умолчанию).\n\n"
                "Включить: /autoreport day|week|month ЧЧ:ММ\n"
                "Например: /autoreport month 21:00 — в день зарплаты в 21:00 за прошлый цикл.\n"
                "Можно включить только нужные периоды, каждый со своим временем."
            )
        return

    if args[0] == "off":
        report_repo.disable_all(conn, chat_record.id)
        await message.answer("Все авто-отчёты выключены.")
        return

    period = _CHART_PERIODS.get(args[0])
    if period is None:
        await message.answer("Период: day, week или month. Например: /autoreport month 21:00")
        return
    if len(args) < 2:
        await message.answer(f"Укажи время или off. Например: /autoreport {args[0]} 21:00")
        return
    if args[1] == "off":
        report_repo.disable(conn, chat_record.id, period)
        await message.answer(f"Авто-отчёт «{_AUTOREPORT_LABEL[period]}» выключен.")
        return

    hm = _parse_hhmm(args[1])
    if hm is None:
        await message.answer("Время в формате ЧЧ:ММ, например 21:00.")
        return
    report_repo.set_schedule(conn, chat_record.id, period, hm[0], hm[1])
    await message.answer(
        f"Готово: отчёт «{_AUTOREPORT_LABEL[period]}» будет приходить "
        f"{_AUTOREPORT_WHEN[period]} в {hm[0]:02d}:{hm[1]:02d}."
    )


@router.message(Command("charttheme"))
async def cmd_charttheme(
    message: Message,
    command: CommandObject,
    conn: sqlite3.Connection,
    chat_record: Chat,
) -> None:
    arg = (command.args or "").strip().lower()
    if arg in ("light", "светлая", "светлый"):
        chat_repo.set_chart_theme(conn, chat_record.id, "light")
        await message.answer("Тема графиков: светлая.")
        return
    if arg in ("dark", "тёмная", "темная", "тёмный", "темный"):
        chat_repo.set_chart_theme(conn, chat_record.id, "dark")
        await message.answer("Тема графиков: тёмная.")
        return
    await message.answer(
        f"Тема графиков сейчас: {chat_record.chart_theme}.\n"
        "Переключить: /charttheme light или /charttheme dark"
    )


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
        f"💸 Расходы: {money(total, chat.currency, hide)}", "",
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
    for kind in ("income", "expense"):
        if kind not in grouped:
            continue
        lines.append("")
        lines.append(f"{_KIND_LABELS[kind]}: {money(totals[kind], chat.currency, hide)}")
        for name, amount in grouped[kind]:
            lines.append(f"• {esc(name)} — {hide_money(f'{amount:.2f}', hide)}")

    saving = totals.get("saving", 0.0)
    withdrawal = totals.get("withdrawal", 0.0)
    if not chat.hide_savings and (saving > 0 or withdrawal > 0):
        lines.append("")
        lines.append("🐷 Копилка:")
        if saving > 0:
            lines.append(f"• Отложено: {money(saving, chat.currency, hide)}")
        if withdrawal > 0:
            lines.append(f"• Возврат: {money(withdrawal, chat.currency, hide)}")
    return "\n".join(lines)


def _render_today_block(pos: TodayPosition, currency: str, hide: bool) -> str:
    if pos.target_day <= 0:
        return ""
    plan = money(pos.target_day, currency, hide)
    days = f" × {pos.days_left} дн." if pos.days_left > 0 else ""
    head = (
        f"📍 Сегодня: потрачено {money(pos.today_spent, currency, hide)}\n"
        f"/ план {plan}{days}"
    )
    if pos.over:
        return f"{head}\n⚠ Превышение плана на {money(abs(pos.remaining), currency, hide)}"
    return f"{head}\nОсталось на сегодня: {money(pos.remaining, currency, hide)}"


def _render_savings_block(budget, currency: str, hide: bool) -> str:
    if (
        budget.savings_balance <= 0
        and budget.saving_total <= 0
        and budget.withdrawal_total <= 0
    ):
        return "🐷 Накоплений пока нет."
    lines = [f"🐷 Накоплено всего: {money(budget.savings_balance, currency, hide)}"]
    if budget.saving_total > 0 or budget.withdrawal_total > 0:
        lines.append("")
        lines.append("В этом цикле:")
        if budget.saving_total > 0:
            lines.append(f"• Отложено: {money(budget.saving_total, currency, hide)}")
        if budget.withdrawal_total > 0:
            lines.append(f"• Возвращено: {money(budget.withdrawal_total, currency, hide)}")
    return "\n".join(lines)


def _render_budget_block(
    budget, currency: str, hide: bool,
    show_daily_plan: bool = True, show_breakdown: bool = True,
    show_savings: bool = True,
) -> str:
    days_left = budget.days_remaining()
    daily_spent = budget.expense_total - budget.lump_total
    lines = [f"💰 Кошелёк: {money(budget.wallet_balance, currency, hide)}"]
    if show_savings and budget.savings_balance > 0:
        lines.append(f"🐷 Накоплено: {money(budget.savings_balance, currency, hide)}")

    if show_breakdown:
        lines.append("")
        lines.append("В этом цикле:")
        lines.append(f"• Доход: +{money(budget.income_total, currency, hide)}")
        if show_savings and (budget.saving_total > 0 or budget.withdrawal_total > 0):
            lines.append("• Копилка:")
            if budget.saving_total > 0:
                lines.append(f"   – Отложено: {money(budget.saving_total, currency, hide)}")
            if budget.withdrawal_total > 0:
                lines.append(f"   – Возвращено: {money(budget.withdrawal_total, currency, hide)}")
        if budget.lump_total > 0 or daily_spent > 0:
            lines.append("• Траты:")
            if budget.lump_total > 0:
                lines.append(f"   – Разовые: {money(budget.lump_total, currency, hide)}")
            if daily_spent > 0:
                lines.append(f"   – Ежедневные: {money(daily_spent, currency, hide)}")

    if show_daily_plan:
        lines.append("")
        if days_left > 0:
            line = f"На день: {money(budget.remaining_per_day(), currency, hide)} × {days_left} дн."
            raw = max(0.0, budget.wallet_balance) / days_left
            if budget.max_daily_plan is not None and raw > budget.max_daily_plan + 1e-9:
                line += f"\n(ограничено лимитом {money(budget.max_daily_plan, currency, hide)})"
            lines.append(line)
        else:
            lines.append("Цикл завершён.")
    return "\n".join(lines)
