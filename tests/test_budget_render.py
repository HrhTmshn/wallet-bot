import sqlite3
from datetime import datetime, timezone

from wallet.domain.budget import MonthBudget, TodayPosition
from wallet.storage import category_repo, chat_repo, transaction_repo
from wallet.storage.db import migrations_dir, run_migrations
from wallet.telegram.format import NBSP, fmt_money
from wallet.telegram.routers.reports import (
    _render_budget_block,
    _render_period_overview,
    _render_today_block,
)


def _budget(**over) -> MonthBudget:
    base = dict(
        period_start_utc=datetime(2026, 6, 1, tzinfo=timezone.utc),
        period_end_utc=datetime(2030, 1, 1, tzinfo=timezone.utc),
        income_total=10000.0,
        saving_total=4000.0,
        expense_total=4950.0,
        lump_total=4000.0,
        withdrawal_total=2000.0,
        wallet_balance=3050.0,
        savings_balance=2000.0,
    )
    base.update(over)
    return MonthBudget(**base)


def test_fmt_money_uses_nbsp():
    assert fmt_money(76.0, "UAH") == f"76.00{NBSP}UAH"
    assert " " not in fmt_money(76.0, "UAH").replace(NBSP, "")  # only the NBSP separator


def test_wallet_label_shortened():
    out = _render_budget_block(_budget(), "UAH", False)
    assert "💰 Кошелёк:" in out
    assert "Кошелёк для трат" not in out


def test_withdrawal_shown_in_savings_group():
    # Fix #3: a savings withdrawal is visible and the breakdown adds up to «Накоплено».
    out = _render_budget_block(_budget(), "UAH", False)
    assert "• Копилка:" in out
    assert "Отложено:" in out
    assert "Возвращено:" in out


def test_spending_grouped():
    out = _render_budget_block(_budget(), "UAH", False)
    assert "• Траты:" in out
    assert "Разовые:" in out
    assert "Ежедневные:" in out


def test_no_withdrawal_hides_returned_line():
    out = _render_budget_block(_budget(withdrawal_total=0.0, wallet_balance=1050.0,
                                       savings_balance=4000.0), "UAH", False)
    assert "Отложено:" in out
    assert "Возвращено:" not in out


def test_show_daily_plan_flag():
    with_plan = _render_budget_block(_budget(), "UAH", False, show_daily_plan=True)
    without = _render_budget_block(_budget(), "UAH", False, show_daily_plan=False)
    assert "На день:" in with_plan
    assert "На день:" not in without


def test_show_breakdown_flag_for_month():
    # /month hides «В этом цикле» (duplicates the category overview), the balance stays.
    full = _render_budget_block(_budget(), "UAH", False, show_breakdown=True)
    trimmed = _render_budget_block(_budget(), "UAH", False, show_breakdown=False)
    assert "В этом цикле:" in full
    assert "В этом цикле:" not in trimmed
    assert "💰 Кошелёк:" in trimmed  # balance + plan stay


def _overview_chat():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    run_migrations(conn, migrations_dir())
    chat_repo.create_pending(conn, 7001, "private", "T")
    chat_repo.set_status(conn, 7001, "active")
    chat = chat_repo.get_by_tg_id(conn, 7001)
    when = datetime(2026, 6, 10, 12, 0, tzinfo=timezone.utc)
    for name, kind, amt in [
        ("Зарплата", "income", 10000.0),
        ("Еда", "expense", 400.0),
        ("Накопления", "saving", 5000.0),
        ("Возврат из накоплений", "withdrawal", 2500.0),
    ]:
        cat = category_repo.create(conn, chat.id, name, kind)
        transaction_repo.create(
            conn, chat_id=chat.id, category_id=cat.id, amount=amt,
            kind=kind, source="manual", occurred_at=when,
        )
    return conn, chat


def test_month_overview_groups_savings():
    conn, chat = _overview_chat()
    start = datetime(2026, 6, 1, tzinfo=timezone.utc)
    end = datetime(2026, 7, 1, tzinfo=timezone.utc)
    out = _render_period_overview(conn, chat, start, end, "H")
    assert "🐷 Копилка:" in out
    assert "Отложено:" in out
    assert "Возврат:" in out
    # no separate per-kind headers for savings any more
    assert "Накопления:" not in out
    assert "Возвраты:" not in out
    # income/expenses are still itemized by category
    assert "💰 Доходы:" in out
    assert "Еда" in out


def _pos(**over) -> TodayPosition:
    base = dict(today_spent=950.0, target_day=160.53, remaining=-789.47, over=True, days_left=19)
    base.update(over)
    return TodayPosition(**base)


def test_today_plan_carries_days():
    out = _render_today_block(_pos(), "UAH", False)
    assert "19 дн." in out  # days moved onto the plan line


def test_today_no_days_when_zero():
    out = _render_today_block(_pos(days_left=0), "UAH", False)
    assert "дн." not in out


def test_today_amounts_use_nbsp():
    out = _render_today_block(_pos(), "UAH", False)
    assert f"789.47{NBSP}UAH" in out  # warning amount glued to currency
