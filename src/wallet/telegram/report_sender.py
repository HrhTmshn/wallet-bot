"""Build and send a chart report (2 images as an album + AI advice).
Shared path for the /chart command and the auto-report scheduler."""
from __future__ import annotations

import sqlite3

from aiogram import Bot
from aiogram.types import BufferedInputFile, InputMediaPhoto

from wallet.ai.interfaces import AdviceGenerator
from wallet.ai.prompts import build_advice_prompt
from wallet.domain.budget import build_cycle_budget
from wallet.domain.models import Chat
from wallet.infra.log import get_logger
from wallet.storage import transaction_repo
from wallet.telegram import charts
from wallet.telegram.format import esc

logger = get_logger("report_sender")

_CAPTION_LIMIT = 1024  # Telegram's photo caption limit


async def send_report(
    bot: Bot,
    conn: sqlite3.Connection,
    chat: Chat,
    period: str,
    back: int,
    advice_generator: AdviceGenerator,
) -> bool:
    """Return False if the period has no expenses (nothing sent)."""
    start, end, label = charts.period_bounds(chat, period, back)
    split = transaction_repo.aggregate_expense_split(conn, chat.id, start, end)
    if not split:
        return False

    theme, cur, hide = chat.chart_theme, chat.currency, chat.hide_amounts
    spent_daily = sum(d for _, d, _ in split)
    spent_lump = sum(lp for _, _, lp in split)

    breakdown_png = charts.render_breakdown(
        split, cur, f"Расходы по категориям ({label})", theme
    )
    plan_png = charts.render_plan(
        conn, chat, start, end, f"Дневной план и факт ({label})", theme
    )

    advice = await _advice(
        conn, chat, period, back, label, cur, spent_daily, spent_lump,
        days=max(1, (end - start).days),
        notes=transaction_repo.aggregate_notes_for_advice(conn, chat.id, start, end),
        advice_generator=advice_generator,
    )
    caption = cap_parse = None
    if advice:
        caption = f"🧮 <tg-spoiler>{esc(advice)}</tg-spoiler>" if hide else "🧮 " + advice
        cap_parse = "HTML" if hide else None
    caption_inline = caption if caption and len(caption) <= _CAPTION_LIMIT else None

    chat_id = chat.telegram_chat_id
    pngs = [breakdown_png] + ([plan_png] if plan_png else [])
    if len(pngs) == 1:
        await bot.send_photo(
            chat_id, BufferedInputFile(pngs[0], filename="chart.png"),
            has_spoiler=hide, caption=caption_inline, parse_mode=cap_parse,
        )
    else:
        media = [
            InputMediaPhoto(
                media=BufferedInputFile(png, filename=f"chart{i}.png"),
                has_spoiler=hide,
                caption=caption_inline if i == 0 else None,
                parse_mode=cap_parse if i == 0 else None,
            )
            for i, png in enumerate(pngs)
        ]
        await bot.send_media_group(chat_id, media)

    if caption and caption_inline is None:  # advice longer than the caption limit — send it separately
        await bot.send_message(chat_id, caption, parse_mode=cap_parse)
    return True


async def _advice(
    conn, chat, period, back, label, cur, spent_daily, spent_lump, *,
    days, notes, advice_generator,
) -> str | None:
    income = saved = available_daily = wallet_balance = daily_plan = None
    if back == 0:  # the "current" balance/plan only make sense for the current period
        budget = build_cycle_budget(
            conn, chat.id, chat.timezone, chat.pay_day, max_daily_plan=chat.max_daily_plan
        )
        wallet_balance = budget.wallet_balance
        daily_plan = budget.remaining_per_day()
        if period == "month":
            income = budget.income_total
            saved = budget.saving_total
            available_daily = budget.available_for_daily
    payload = build_advice_prompt(
        label, period, cur,
        spent_daily=spent_daily, spent_lump=spent_lump, days=days, notes_rows=notes,
        income=income, saved=saved, available_daily=available_daily,
        wallet_balance=wallet_balance, daily_plan=daily_plan,
    )
    try:
        return await advice_generator.advise(payload)
    except Exception:
        logger.exception("advice generation failed for chat=%s period=%s", chat.id, period)
        return None
